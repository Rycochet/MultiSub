using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using MediaBrowser.Common.Configuration;
using MediaBrowser.Controller.Configuration;
using MediaBrowser.Controller.Entities;
using MediaBrowser.Controller.Entities.Movies;
using MediaBrowser.Controller.Entities.TV;
using MediaBrowser.Controller.Library;
using MediaBrowser.Controller.Plugins;
using MediaBrowser.Controller.Session;
using MediaBrowser.Model.Dto;
using MediaBrowser.Model.Entities;
using MediaBrowser.Model.Logging;
using MediaBrowser.Model.Session;

namespace Emby.Plugins.MultiSub
{
    /// <summary>Emby starts this by itself, and stops it when it shuts down.</summary>
    public class PlaybackListener : IServerEntryPoint
    {
        /// <summary>What a session is playing, for as long as it does.</summary>
        private class Watch
        {
            public BaseItem Item;
            public string SourceId;
            public string Path;
            // The language to tell them about, or null if there is nothing to tell
            public volatile string Language;
            public int Told;
        }

        private readonly ISessionManager _sessions;
        private readonly ILibraryManager _library;
        private readonly IUserManager _users;
        private readonly ILogger _log;
        private readonly Sender _sender;
        private readonly ServiceLanguages _languages;
        private Timer _timer;
        private readonly ConcurrentDictionary<string, Watch> _watching = new ConcurrentDictionary<string, Watch>();

        public PlaybackListener(ISessionManager sessions, ILibraryManager library, IUserManager users, ILogManager logManager,
            IApplicationPaths paths, IServerConfigurationManager config)
        {
            _sessions = sessions;
            Texts.Server = () => config.Configuration.UICulture;
            _library = library;
            _users = users;
            _log = logManager.GetLogger(Plugin.Title);
            _sender = new Sender(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false },
                TimeSpan.FromSeconds(5), () => DateTime.UtcNow, x => _log.Info("{0}", x), x => _log.Error("{0}", x));
            _languages = new ServiceLanguages(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false },
                TimeSpan.FromSeconds(5), Path.Combine(paths.PluginConfigurationsPath, Plugin.Title + ".languages.json"),
                x => _log.Info("{0}", x), x => _log.Error("{0}", x));
        }

        public void Run()
        {
            Plugin.Instance.Service = _languages;
            _timer = new Timer(_ => Task.Run(RefreshLanguages), null, Timeout.Infinite, Timeout.Infinite);
            _timer.Change(0, Timeout.Infinite);
            _sessions.PlaybackStart += OnPlaybackStart;
            _sessions.PlaybackStopped += OnPlaybackStopped;
            _library.ItemUpdated += OnItemUpdated;
        }

        public void Dispose()
        {
            _timer?.Dispose();
            _sessions.PlaybackStart -= OnPlaybackStart;
            _sessions.PlaybackStopped -= OnPlaybackStopped;
            _library.ItemUpdated -= OnItemUpdated;
        }

        // Every hour, or sooner if it didn't work, as the service may still be starting
        private async Task RefreshLanguages()
        {
            var worked = false;
            try
            {
                var options = Plugin.Instance.Options;
                worked = !options.Enabled || await _languages.Refresh(options.ServiceUrl).ConfigureAwait(false);
            }
            catch (Exception error)
            {
                _log.ErrorException("Couldn't read the languages of the subtitle service", error);
            }
            try
            {
                _timer.Change(worked ? TimeSpan.FromHours(1) : TimeSpan.FromMinutes(5), Timeout.InfiniteTimeSpan);
            }
            catch (ObjectDisposedException)
            {
                // Emby is stopping
            }
        }

        // Emby waits for these three, so everything else happens in the background

        private void OnPlaybackStart(object sender, PlaybackProgressEventArgs args)
        {
            var session = args.Session?.Id;
            if (!(args.Item is Movie || args.Item is Episode))
            {
                if (session != null)
                {
                    _watching.TryRemove(session, out _);
                }
                return;
            }
            var watch = new Watch { Item = args.Item, SourceId = args.MediaSourceId };
            if (session != null)
            {
                _watching[session] = watch;
            }
            var user = args.Session?.UserInternalId ?? 0;
            var sound = args.Session?.PlayState?.AudioStreamIndex;
            Task.Run(() => Check(watch, user, sound));
        }

        private void OnPlaybackStopped(object sender, PlaybackStopEventArgs args)
        {
            var session = args.Session?.Id;
            // The next video can start before the last one is reported as stopped
            if (session != null && _watching.TryGetValue(session, out var watch)
                && (args.Item == null || args.Item.InternalId == watch.Item.InternalId))
            {
                ((ICollection<KeyValuePair<string, Watch>>)_watching).Remove(new KeyValuePair<string, Watch>(session, watch));
            }
        }

        private void OnItemUpdated(object sender, ItemChangeEventArgs args)
        {
            // Emby calls this for every item in a library scan
            if (_watching.IsEmpty || args.Item == null)
            {
                return;
            }
            foreach (var pair in _watching)
            {
                var watch = pair.Value;
                if (watch.Language != null
                    && (args.Item.InternalId == watch.Item.InternalId || args.Item.Path == watch.Path))
                {
                    Task.Run(() => Tell(pair.Key, watch));
                }
            }
        }

        /// <summary>Asks for what is missing, and remembers if this person is waiting for something.</summary>
        private async Task Check(Watch watch, long userId, int? soundIndex)
        {
            try
            {
                var options = Plugin.Instance.Options;
                if (!options.Enabled || string.IsNullOrWhiteSpace(options.ServiceUrl) || !IsInLibraries(watch.Item, options))
                {
                    return;
                }
                var source = Source(watch.Item, watch.SourceId);
                watch.Path = source?.Path ?? watch.Item.Path;
                if (!Missing.IsFile(watch.Path))
                {
                    return;
                }
                var subtitles = Subtitles(watch.Item, source);
                var wanted = Plugin.Instance.Wanted(options);
                var missing = Missing.Find(subtitles, wanted.Always);
                var extras = Missing.Find(subtitles, wanted.OnRequest);
                if (userId != 0)
                {
                    var settings = _users.GetUserById(userId)?.Configuration;
                    var language = Notice.SubtitleLanguage(settings?.SubtitleLanguagePreference,
                        settings?.AudioLanguagePreference, wanted.Otherwise);
                    if (language.Length > 0 && Missing.Find(subtitles, new[] { language }).Count > 0)
                    {
                        watch.Language = language;
                        if (options.AskForOthers && !wanted.Normal.Contains(language) && !extras.Contains(language) && settings != null
                            && Notice.Wants(settings.SubtitleMode.ToString(), Sound(source, soundIndex),
                                settings.SubtitleLanguagePreference, settings.AudioLanguagePreference, wanted.Otherwise))
                        {
                            extras.Add(language);
                        }
                    }
                }
                missing.AddRange(extras);
                if (missing.Count > 0)
                {
                    await _sender.Send(options.ServiceUrl, watch.Path, string.Join(", ", missing), extras).ConfigureAwait(false);
                }
            }
            catch (Exception error)
            {
                _log.ErrorException("Couldn't check the subtitles of {0}", error, watch.Item.Name);
            }
        }

        /// <summary>Tells someone if the subtitles that they were waiting for are there now.</summary>
        private async Task Tell(string sessionId, Watch watch)
        {
            try
            {
                var options = Plugin.Instance.Options;
                var language = watch.Language;
                var item = _library.GetItemById(watch.Item.InternalId) ?? watch.Item;
                var source = Source(item, watch.SourceId);
                var subtitles = Subtitles(item, source);
                if (!options.Enabled || !options.Notify || Missing.Find(subtitles, new[] { language }).Count > 0)
                {
                    return;
                }
                var session = _sessions.Sessions.FirstOrDefault(x => x.Id == sessionId);
                if (session == null || !_watching.TryGetValue(sessionId, out var current) || current != watch
                    || Interlocked.Exchange(ref watch.Told, 1) != 0)
                {
                    return;
                }
                watch.Language = null;
                var wanted = Plugin.Instance.Wanted(options);
                var settings = _users.GetUserById(session.UserInternalId)?.Configuration;
                var sound = Sound(source, session.PlayState?.AudioStreamIndex);
                if (settings == null || !session.SupportsCommand(GeneralCommandType.DisplayMessage)
                    || !Notice.Wants(settings.SubtitleMode.ToString(), sound, settings.SubtitleLanguagePreference,
                        settings.AudioLanguagePreference, wanted.Otherwise))
                {
                    return;
                }
                var requested = _sender.WasAccepted(watch.Path)
                    ? Missing.Find(subtitles, wanted.Always) : new List<string>();
                requested.AddRange(Missing.Find(subtitles, wanted.OnRequest).Where(x => _sender.WasRequested(watch.Path, x)));
                await _sessions.SendMessageCommand(null, sessionId, new MessageCommand
                {
                    Header = Notice.Title(language),
                    Text = Notice.Text(language, _sender.WasRequested(watch.Path, language), requested),
                    TimeoutMs = 30000
                }, CancellationToken.None).ConfigureAwait(false);
                _log.Info("Told someone on {0} that {1} subtitles are ready: {2}", session.Client, language, watch.Path);
            }
            catch (Exception error)
            {
                _log.ErrorException("Couldn't tell someone about the subtitles of {0}", error, watch.Item.Name);
            }
        }

        // The version that is playing, if there is more than one
        private MediaSourceInfo Source(BaseItem item, string sourceId)
        {
            var sources = item.GetMediaSources(true, false, _library.GetLibraryOptions(item));
            return sources.FirstOrDefault(x => x.Id == sourceId) ?? sources.FirstOrDefault(x => x.Path == item.Path);
        }

        private static List<Subtitle> Subtitles(BaseItem item, MediaSourceInfo source)
        {
            return (source?.MediaStreams ?? item.GetMediaStreams())
                .Where(x => x.Type == MediaStreamType.Subtitle)
                .Select(x => new Subtitle
                {
                    Language = x.Language,
                    Title = x.Title,
                    Codec = x.Codec,
                    Path = x.IsExternal ? x.Path : null,
                    Forced = x.IsForced
                }).ToList();
        }

        private static string Sound(MediaSourceInfo source, int? index)
        {
            var tracks = source?.MediaStreams?.Where(x => x.Type == MediaStreamType.Audio).ToList() ?? new List<MediaStream>();
            return (tracks.FirstOrDefault(x => x.Index == (index ?? source?.DefaultAudioStreamIndex)) ?? tracks.FirstOrDefault())?.Language;
        }

        private bool IsInLibraries(BaseItem item, PluginOptions options)
        {
            var ids = Plugin.Instance.Libraries(options);
            return _library.GetCollectionFolders(item).Any(x => ids.Contains(x.InternalId.ToString()));
        }
    }
}
