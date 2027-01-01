using System;
using System.Collections.Generic;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using MediaBrowser.Common;
using MediaBrowser.Model.Logging;
using MediaBrowser.Model.Tasks;

namespace Emby.Plugins.MultiSub
{
    /// <summary>Emby finds this by itself, and runs it every day. It never restarts Emby.</summary>
    public class UpdateTask : IScheduledTask
    {
        private readonly IApplicationHost _host;
        private readonly ILogger _log;
        private readonly Updater _updater;

        public UpdateTask(IApplicationHost host, ILogManager logManager)
        {
            _host = host;
            _log = logManager.GetLogger(Plugin.Title);
            _updater = new Updater(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false },
                TimeSpan.FromMinutes(5), x => _log.Info("{0}", x), x => _log.Error("{0}", x));
        }

        public string Name => Texts.Get("updateTask");

        public string Key => "MultiSubUpdate";

        public string Description => Texts.Get("updateHelp");

        public string Category => Plugin.Title;

        public IEnumerable<TaskTriggerInfo> GetDefaultTriggers()
        {
            yield return new TaskTriggerInfo
            {
                Type = TaskTriggerInfo.TriggerInterval,
                IntervalTicks = TimeSpan.FromDays(1).Ticks
            };
        }

        public async Task Execute(CancellationToken cancellationToken, IProgress<double> progress)
        {
            var plugin = Plugin.Instance;
            if (!plugin.Options.AutoUpdate)
            {
                _log.Info("Updating the plugin is turned off in its settings");
                return;
            }
            // Emby loads plugins from memory, so the assembly itself doesn't know where its file is
            if (await _updater.Update(plugin.AssemblyFilePath, GetType().Assembly.GetName().Version, cancellationToken).ConfigureAwait(false))
            {
                _host.NotifyPendingRestart();
            }
        }
    }
}
