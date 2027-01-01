using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Linq;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;

namespace Emby.Plugins.MultiSub
{
    /// <summary>
    /// Tells the subtitle service which video is playing. It never throws, and doesn't
    /// send the same file again for a while unless the service couldn't be reached.
    /// </summary>
    public class Sender
    {
        public static readonly TimeSpan Wait = TimeSpan.FromMinutes(10);

        private readonly ConcurrentDictionary<string, DateTime> _sent = new ConcurrentDictionary<string, DateTime>();
        private readonly ConcurrentDictionary<string, bool> _accepted = new ConcurrentDictionary<string, bool>();
        private readonly HttpClient _http;
        private readonly Func<DateTime> _now;
        private readonly Action<string> _info;
        private readonly Action<string> _error;

        public Sender(HttpMessageHandler handler, TimeSpan timeout, Func<DateTime> now, Action<string> info, Action<string> error)
        {
            _http = new HttpClient(handler) { Timeout = timeout };
            _now = now;
            _info = info;
            _error = error;
        }

        /// <summary>The address to send to, or null if the setting isn't a web address.</summary>
        public static Uri Address(string setting)
        {
            var url = (setting ?? "").Trim();
            if (url.Length == 0)
            {
                return null;
            }
            url = (url.Contains("://") ? url : "http://" + url).TrimEnd('/');
            if (!url.EndsWith("/play", StringComparison.OrdinalIgnoreCase))
            {
                url += "/play";
            }
            return Uri.TryCreate(url, UriKind.Absolute, out var uri)
                && (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps) ? uri : null;
        }

        /// <summary>Whether the service has accepted this file since Emby started.</summary>
        public bool WasAccepted(string file) => file != null && _accepted.ContainsKey(file);

        /// <summary>Whether the service has agreed to make a language or pair that it doesn't normally make for this file.</summary>
        public bool WasRequested(string file, string language) => _accepted.ContainsKey(Key(file, language));

        /// <summary>
        /// Returns whether the service accepted it. The extras are languages, or merged pairs like
        /// "fr+en", that aren't normally made. They're for this file only.
        /// </summary>
        public async Task<bool> Send(string address, string file, string missing, IEnumerable<string> extras = null)
        {
            var uri = Address(address);
            if (uri == null)
            {
                _error("The service address isn't a web address, so nothing was sent");
                return false;
            }
            // Someone else may have started the same file without needing these languages
            var all = (extras ?? new string[0]).ToList();
            var extra = all.Where(x => Claim(Key(file, x))).ToList();
            if (all.Count > 0 ? extra.Count == 0 : !Claim(file))
            {
                return false;
            }
            try
            {
                var message = new Dictionary<string, object> { ["file"] = file, ["event"] = "play", ["source"] = "emby" };
                if (extra.Count > 0)
                {
                    foreach (var part in extra.GroupBy(x => x.Contains("+") ? "merged" : "languages"))
                    {
                        message[part.Key] = part.ToList();
                    }
                    _sent[file] = _now();
                }
                var body = JsonSerializer.Serialize(message);
                using (var content = new StringContent(body, Encoding.UTF8, "application/json"))
                using (var response = await _http.PostAsync(uri, content).ConfigureAwait(false))
                {
                    var code = (int)response.StatusCode;
                    if (code >= 200 && code < 300)
                    {
                        _accepted[file] = true;
                        _info("Asked for " + missing + ": " + file);
                        if (extra.Count > 0)
                        {
                            ReadExtra(await response.Content.ReadAsStringAsync().ConfigureAwait(false), file, extra);
                        }
                        return true;
                    }
                    _error("The subtitle service answered with error " + code + " for " + file);
                    if (code != 400) // It won't take this file later either
                    {
                        Forget(file, extra);
                    }
                    return false;
                }
            }
            catch (Exception error)
            {
                Forget(file, extra);
                _error(error is OperationCanceledException
                    ? "The subtitle service took too long to answer for " + file
                    : "Couldn't reach the subtitle service: " + error.GetBaseException().Message);
                return false;
            }
        }

        private static string Key(string file, string language) => file + "\n" + language;

        private void Forget(string file, IEnumerable<string> extra)
        {
            _sent.TryRemove(file, out _);
            foreach (var language in extra)
            {
                _sent.TryRemove(Key(file, language), out _);
            }
        }

        // A service that doesn't know about extra languages has neither list in its answer
        private void ReadExtra(string answer, string file, IEnumerable<string> extra)
        {
            foreach (var language in extra)
            {
                if (Has(answer, "requested", language))
                {
                    _accepted[Key(file, language)] = true;
                }
                else if (Has(answer, "unsupported", language))
                {
                    _info("The subtitle service can't make " + language + " for " + file);
                }
            }
        }

        private static bool Has(string answer, string list, string language)
        {
            try
            {
                using (var json = JsonDocument.Parse(answer))
                {
                    return json.RootElement.ValueKind == JsonValueKind.Object
                        && json.RootElement.TryGetProperty(list, out var values) && values.ValueKind == JsonValueKind.Array
                        && values.EnumerateArray().Any(x => x.ValueKind == JsonValueKind.String && x.GetString() == language);
                }
            }
            catch (JsonException)
            {
                return false;
            }
        }

        private bool Claim(string file)
        {
            var now = _now();
            foreach (var old in _sent)
            {
                if (now - old.Value >= Wait)
                {
                    _sent.TryRemove(old.Key, out _);
                }
            }
            return _sent.TryAdd(file, now);
        }
    }
}
