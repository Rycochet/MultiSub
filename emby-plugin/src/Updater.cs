using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace Emby.Plugins.MultiSub
{
    /// <summary>A version of the plugin that can be downloaded.</summary>
    public class Release
    {
        public Version Version;
        public string Url;
        public string Digest;

        /// <summary>
        /// The newest finished release of the plugin, or null if there is none, and how many releases
        /// there were of any kind. The repository also has releases of the service, with another tag.
        /// </summary>
        public static Release Newest(string answer, out int count)
        {
            using (var json = JsonDocument.Parse(answer))
            {
                count = json.RootElement.GetArrayLength();
                Release newest = null;
                foreach (var release in json.RootElement.EnumerateArray())
                {
                    var version = FromTag(Text(release, "tag_name"));
                    if (version == null || IsTrue(release, "draft") || IsTrue(release, "prerelease")
                        || (newest != null && version <= newest.Version))
                    {
                        continue;
                    }
                    newest = new Release { Version = version };
                    if (release.TryGetProperty("assets", out var assets) && assets.ValueKind == JsonValueKind.Array)
                    {
                        foreach (var asset in assets.EnumerateArray().Where(x => Text(x, "name") == Updater.FileName))
                        {
                            newest.Url = Text(asset, "browser_download_url");
                            newest.Digest = Text(asset, "digest");
                        }
                    }
                }
                return newest;
            }
        }

        /// <summary>The version in a tag like "emby-v1.2.3", or null if it's anything else.</summary>
        public static Version FromTag(string tag)
        {
            var match = Regex.Match(tag ?? "", @"\Aemby-v([0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5})\z");
            return match.Success ? Version.Parse(match.Groups[1].Value) : null;
        }

        /// <summary>An assembly has four numbers and a release three, and 1.2.3.0 is the same as 1.2.3.</summary>
        public static Version Short(Version version)
        {
            return version == null ? null : new Version(version.Major, version.Minor, Math.Max(version.Build, 0));
        }

        /// <summary>Whether the file is the one that was released. Never true without a SHA-256.</summary>
        public static bool IsIntact(byte[] file, string digest)
        {
            if (!Regex.IsMatch(digest ?? "", @"\Asha256:[0-9a-fA-F]{64}\z"))
            {
                return false;
            }
            using (var sha = SHA256.Create())
            {
                var found = string.Concat(sha.ComputeHash(file).Select(x => x.ToString("x2")));
                return string.Equals(found, digest.Substring("sha256:".Length), StringComparison.OrdinalIgnoreCase);
            }
        }

        private static string Text(JsonElement item, string name)
        {
            return item.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;
        }

        private static bool IsTrue(JsonElement item, string name)
        {
            return item.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.True;
        }
    }

    /// <summary>
    /// Replaces the plugin's file with a newer release. Emby has the running one in memory, so the new
    /// one is used after a restart. Nothing here needs Emby.
    /// </summary>
    public class Updater
    {
        public const string AssemblyName = "Emby.Plugins.MultiSub";
        public const string FileName = AssemblyName + ".dll";

        // Emby only loads files that end in .dll
        public const string Temporary = ".new";

        public const int MaxFile = 10 * 1024 * 1024;
        private const int MaxList = 10 * 1024 * 1024;
        private const int MaxRedirects = 5;
        private const int PageSize = 100;
        private const int MaxPages = 10;
        private const string Releases = "https://api.github.com/repos/Rycochet/MultiSub/releases";

        private readonly HttpClient _http;
        private readonly TimeSpan _timeout;
        private readonly Action<string> _info;
        private readonly Action<string> _error;

        /// <summary>The handler must not follow redirects by itself.</summary>
        public Updater(HttpMessageHandler handler, TimeSpan timeout, Action<string> info, Action<string> error)
        {
            _http = new HttpClient(handler) { Timeout = Timeout.InfiniteTimeSpan };
            _timeout = timeout;
            _info = info;
            _error = error;
        }

        /// <summary>
        /// Returns whether Emby has to be restarted to use a newer version. It only throws when it's
        /// cancelled, and any other problem leaves the file as it was.
        /// </summary>
        public async Task<bool> Update(string file, Version running, CancellationToken cancel)
        {
            using (var limit = CancellationTokenSource.CreateLinkedTokenSource(cancel))
            {
                limit.CancelAfter(_timeout);
                try
                {
                    return await Install(file, Release.Short(running), limit.Token).ConfigureAwait(false);
                }
                catch (Exception error) when (!cancel.IsCancellationRequested)
                {
                    _error("Couldn't update the plugin: " + (error is OperationCanceledException
                        ? "it took too long" : error.GetBaseException().Message));
                    return false;
                }
            }
        }

        private async Task<bool> Install(string file, Version running, CancellationToken cancel)
        {
            if (string.IsNullOrEmpty(file) || !File.Exists(file))
            {
                throw new InvalidOperationException("its file wasn't found");
            }
            var release = await Find(cancel).ConfigureAwait(false);
            if (release == null || release.Version <= running)
            {
                _info(release == null ? "There is no release of the plugin yet" : "The plugin is up to date: " + running);
                return false;
            }
            // From an earlier update, or someone did it by hand
            var installed = Installed(file);
            if (installed != null && installed >= release.Version)
            {
                _info("Version " + installed + " will be used after Emby is restarted");
                return true;
            }
            if (release.Url == null)
            {
                throw new InvalidOperationException("release " + release.Version + " has no " + FileName);
            }
            if (release.Digest == null)
            {
                throw new InvalidOperationException("release " + release.Version + " has no checksum");
            }
            var content = await Get(new Uri(release.Url), MaxFile, cancel).ConfigureAwait(false);
            if (!Release.IsIntact(content, release.Digest))
            {
                throw new InvalidOperationException("the download of " + release.Version + " doesn't match its checksum");
            }
            Replace(file, content, release.Version);
            _info("Updated from " + running + " to " + release.Version + ", which will be used after Emby is restarted");
            return true;
        }

        private async Task<Release> Find(CancellationToken cancel)
        {
            // The service can have many releases after the last one of the plugin
            for (var page = 1; page <= MaxPages; page++)
            {
                var uri = new Uri(Releases + "?per_page=" + PageSize + "&page=" + page);
                var answer = Encoding.UTF8.GetString(await Get(uri, MaxList, cancel).ConfigureAwait(false));
                var release = Release.Newest(answer, out var count);
                if (release != null || count < PageSize)
                {
                    return release;
                }
            }
            return null;
        }

        private static void Replace(string file, byte[] content, Version version)
        {
            var temporary = file + Temporary;
            try
            {
                using (var stream = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    stream.Write(content, 0, content.Length);
                    stream.Flush(true);
                }
                // With another version inside, it would be downloaded again after every restart
                if (Installed(temporary) != version)
                {
                    throw new InvalidOperationException("the file of release " + version + " isn't that version of the plugin");
                }
                // In one step, so there is always one whole file
                File.Replace(temporary, file, null);
            }
            finally
            {
                File.Delete(temporary);
            }
        }

        /// <summary>The version in a file, or null if it isn't this plugin.</summary>
        private static Version Installed(string file)
        {
            try
            {
                var name = System.Reflection.AssemblyName.GetAssemblyName(file);
                return name.Name == AssemblyName ? Release.Short(name.Version) : null;
            }
            catch (BadImageFormatException)
            {
                return null;
            }
        }

        /// <summary>Whether it's a secure address of GitHub itself.</summary>
        public static bool IsGitHub(Uri uri)
        {
            return uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort && uri.UserInfo.Length == 0
                && (uri.Host == "github.com" || uri.Host == "api.github.com"
                    || uri.Host.EndsWith(".githubusercontent.com", StringComparison.Ordinal));
        }

        private async Task<byte[]> Get(Uri uri, int max, CancellationToken cancel)
        {
            for (var redirects = 0; redirects <= MaxRedirects; redirects++)
            {
                if (!IsGitHub(uri))
                {
                    throw new InvalidOperationException("the address isn't GitHub's: " + uri.GetLeftPart(UriPartial.Authority));
                }
                using (var request = new HttpRequestMessage(HttpMethod.Get, uri))
                {
                    // GitHub refuses a request without one
                    request.Headers.UserAgent.ParseAdd("plugin-updater");
                    using (var response = await _http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancel).ConfigureAwait(false))
                    {
                        var code = (int)response.StatusCode;
                        if (code >= 300 && code < 400 && response.Headers.Location != null)
                        {
                            uri = new Uri(uri, response.Headers.Location);
                            continue;
                        }
                        if (response.StatusCode != HttpStatusCode.OK)
                        {
                            throw new InvalidOperationException(uri.Host + " answered with error " + code);
                        }
                        return await Read(response.Content, max, cancel).ConfigureAwait(false);
                    }
                }
            }
            throw new InvalidOperationException("there were too many redirects");
        }

        private static async Task<byte[]> Read(HttpContent content, int max, CancellationToken cancel)
        {
            using (var stream = await content.ReadAsStreamAsync().ConfigureAwait(false))
            using (var result = new MemoryStream())
            {
                var buffer = new byte[81920];
                int count;
                while ((count = await stream.ReadAsync(buffer, 0, buffer.Length, cancel).ConfigureAwait(false)) > 0)
                {
                    // Not from its headers, as those don't have to be right
                    if (result.Length + count > max)
                    {
                        throw new InvalidOperationException("the download is too large");
                    }
                    result.Write(buffer, 0, count);
                }
                return result.ToArray();
            }
        }
    }
}
