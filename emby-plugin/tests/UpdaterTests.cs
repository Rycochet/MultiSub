using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Security.Cryptography;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public class UpdaterTests : HttpMessageHandler
    {
        private const string Api = "https://api.github.com/repos/Rycochet/MultiSub/releases?per_page=100&page=";
        private const string Download = "https://github.com/Rycochet/MultiSub/releases/download/x/" + Updater.FileName;
        private const string Storage = "https://release-assets.githubusercontent.com/file";

        private static readonly Version Running = new(1, 0, 0, 0);

        private readonly Dictionary<string, Func<HttpResponseMessage>> _pages = new();
        private readonly List<HttpRequestMessage> _requests = new();
        private readonly List<string> _errors = new();
        private readonly string _folder = Directory.CreateTempSubdirectory().FullName;
        private readonly string _file;
        private readonly byte[] _old = Dll("1.0.0.0");
        private readonly byte[] _new = Dll("1.1.0.0");

        public UpdaterTests()
        {
            _file = Path.Combine(_folder, Updater.FileName);
            File.WriteAllBytes(_file, _old);
            _pages[Download] = () => Redirect(Storage);
            _pages[Storage] = () => Answer(_new);
        }

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            Directory.Delete(_folder, true);
        }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            _requests.Add(request);
            return Task.FromResult(_pages.TryGetValue(request.RequestUri.ToString(), out var page)
                ? page() : new HttpResponseMessage(HttpStatusCode.NotFound));
        }

        private static HttpResponseMessage Answer(byte[] content) => new(HttpStatusCode.OK) { Content = new ByteArrayContent(content) };

        private static HttpResponseMessage Redirect(string address)
        {
            var response = new HttpResponseMessage(HttpStatusCode.Found);
            response.Headers.Location = new Uri(address);
            return response;
        }

        /// <summary>A real DLL with nothing in it.</summary>
        private static byte[] Dll(string version, string name = Updater.AssemblyName)
        {
            var metadata = new MetadataBuilder();
            metadata.AddModule(0, metadata.GetOrAddString(Updater.FileName), metadata.GetOrAddGuid(Guid.NewGuid()), default, default);
            metadata.AddAssembly(metadata.GetOrAddString(name), Version.Parse(version), default, default, 0, AssemblyHashAlgorithm.Sha1);
            metadata.AddTypeDefinition(default, default, metadata.GetOrAddString("<Module>"), default,
                MetadataTokens.FieldDefinitionHandle(1), MetadataTokens.MethodDefinitionHandle(1));
            var file = new BlobBuilder();
            new ManagedPEBuilder(new PEHeaderBuilder(imageCharacteristics: Characteristics.Dll | Characteristics.ExecutableImage),
                new MetadataRootBuilder(metadata), new BlobBuilder()).Serialize(file);
            return file.ToArray();
        }

        private static string Digest(byte[] file) => "sha256:" + Convert.ToHexString(SHA256.HashData(file)).ToLowerInvariant();

        private static object Item(string tag, string digest = null, string url = Download, bool draft = false, bool prerelease = false,
            string name = Updater.FileName)
        {
            return new { tag_name = tag, draft, prerelease, assets = new[] { new { name, digest, browser_download_url = url } } };
        }

        private static Release Newest(params object[] releases) => Release.Newest(JsonSerializer.Serialize(releases), out _);

        private void Publish(params object[] releases) => PublishPage(1, releases);

        private void PublishPage(int page, object[] releases)
        {
            _pages[Api + page] = () => Answer(JsonSerializer.SerializeToUtf8Bytes(releases));
        }

        private Task<bool> Update(CancellationToken cancel = default)
        {
            return new Updater(this, TimeSpan.FromSeconds(20), _ => { }, _errors.Add).Update(_file, Running, cancel);
        }

        /// <summary>Only the old file is there, and the log says why.</summary>
        private async Task Refuses(string reason)
        {
            _errors.Clear();
            Assert.False(await Update());
            Assert.Contains(reason, Assert.Single(_errors));
            Assert.Equal(_old, File.ReadAllBytes(_file));
            Assert.Equal(new[] { _file }, Directory.GetFiles(_folder));
        }

        [Theory]
        [InlineData("emby-v1.2.3", "1.2.3")]
        [InlineData("emby-v0.10.0", "0.10.0")]
        [InlineData("docker-v1.2.3", null)]
        [InlineData("v1.2.3", null)]
        [InlineData("emby-v1.2", null)]
        [InlineData("emby-v1.2.3.4", null)]
        [InlineData("emby-v1.2.3-beta", null)]
        [InlineData("emby-v1.2.3\n", null)]
        [InlineData("emby-v99999999999.0.0", null)]
        [InlineData("", null)]
        [InlineData(null, null)]
        public void ReadsTheVersionInATag(string tag, string version)
        {
            Assert.Equal(version, Release.FromTag(tag)?.ToString());
        }

        [Fact]
        public void PicksTheNewestReleaseOfThePlugin()
        {
            var release = Newest(Item("docker-v9.0.0"), Item("emby-v1.9.0"), Item("emby-v1.10.0", "a", "b"),
                Item("emby-v1.2.0"), Item("emby-v3.0.0", draft: true), Item("emby-v4.0.0", prerelease: true), Item("latest"));
            Assert.Equal(new Version(1, 10, 0), release.Version);
            Assert.Equal("a", release.Digest);
            Assert.Equal("b", release.Url);
            Assert.Null(Newest(Item("docker-v9.0.0")));
            Assert.Null(Newest());
        }

        [Fact]
        public void OnlyTakesThePluginsFile()
        {
            Assert.Null(Newest(Item("emby-v1.0.0", "a", name: "Other.dll")).Url);
            Assert.Null(Newest(new { tag_name = "emby-v1.0.0" }).Url);
        }

        [Fact]
        public void ComparesVersionsWithoutTheFourthNumber()
        {
            Assert.Equal(new Version(1, 2, 3), Release.Short(new Version(1, 2, 3, 0)));
            Assert.Equal(new Version(1, 2, 0), Release.Short(new Version(1, 2)));
            Assert.Null(Release.Short(null));
        }

        [Fact]
        public void ChecksTheDigest()
        {
            var file = new byte[] { 1, 2, 3 };
            var digest = Digest(file);
            Assert.True(Release.IsIntact(file, digest));
            Assert.True(Release.IsIntact(file, "sha256:" + digest.Substring(7).ToUpperInvariant()));
            Assert.False(Release.IsIntact(new byte[] { 1, 2, 4 }, digest));
            foreach (var bad in new[] { null, "", "sha256:", digest.Substring(7), "md5:" + digest.Substring(7), digest + "0", digest + "\n" })
            {
                Assert.False(Release.IsIntact(file, bad));
            }
        }

        [Theory]
        [InlineData("https://github.com/a", true)]
        [InlineData("https://api.github.com/a", true)]
        [InlineData("https://GITHUB.com/a", true)]
        [InlineData("https://release-assets.githubusercontent.com/a", true)]
        [InlineData("http://github.com/a", false)]
        [InlineData("https://github.com:8443/a", false)]
        [InlineData("https://someone@github.com/a", false)]
        [InlineData("https://github.com.example.com/a", false)]
        [InlineData("https://notgithub.com/a", false)]
        [InlineData("https://evilgithubusercontent.com/a", false)]
        [InlineData("https://pages.github.io/a", false)]
        [InlineData("file:///etc/passwd", false)]
        public void KnowsGitHubsAddresses(string address, bool known)
        {
            Assert.Equal(known, Updater.IsGitHub(new Uri(address)));
        }

        [Fact]
        public async Task InstallsANewerVersion()
        {
            Publish(Item("docker-v5.0.0"), Item("emby-v1.1.0", Digest(_new)));
            Assert.True(await Update());
            Assert.Empty(_errors);
            Assert.Equal(_new, File.ReadAllBytes(_file));
            Assert.Equal(new[] { _file }, Directory.GetFiles(_folder));
            Assert.Equal(new[] { Api + "1", Download, Storage }, _requests.Select(x => x.RequestUri.ToString()));
        }

        [Fact]
        public async Task SaysNothingAboutTheServer()
        {
            Publish(Item("emby-v1.1.0", Digest(_new)));
            await Update();
            Assert.Equal(3, _requests.Count);
            Assert.All(_requests, x => Assert.Equal("User-Agent: plugin-updater", x.Headers.ToString().Trim()));
        }

        [Fact]
        public async Task DownloadsItOnlyOnceBeforeARestart()
        {
            Publish(Item("emby-v1.1.0", Digest(_new)));
            Assert.True(await Update());
            _requests.Clear();
            Assert.True(await Update());
            Assert.Single(_requests);
            Assert.Empty(_errors);
        }

        [Fact]
        public async Task KeepsANewerFileThatIsAlreadyThere()
        {
            var newer = Dll("1.2.0.0");
            File.WriteAllBytes(_file, newer);
            Publish(Item("emby-v1.1.0", Digest(_new)));
            Assert.True(await Update());
            Assert.Equal(newer, File.ReadAllBytes(_file));
        }

        [Theory]
        [InlineData("emby-v1.0.0")]
        [InlineData("emby-v0.9.0")]
        [InlineData("docker-v2.0.0")]
        public async Task DoesNothingWithoutANewerVersion(string tag)
        {
            Publish(Item(tag, Digest(_new)));
            Assert.False(await Update());
            Assert.Single(_requests);
            Assert.Empty(_errors);
            Assert.Equal(_old, File.ReadAllBytes(_file));
        }

        [Fact]
        public async Task LooksPastManyReleasesOfTheService()
        {
            PublishPage(1, Enumerable.Range(0, 100).Select(x => Item("docker-v1.0." + x)).ToArray());
            PublishPage(2, new[] { Item("emby-v1.1.0", Digest(_new)) });
            Assert.True(await Update());
            Assert.Equal(_new, File.ReadAllBytes(_file));
        }

        [Fact]
        public async Task ReplacesAHalfWrittenFile()
        {
            File.WriteAllText(_file + Updater.Temporary, new string('x', 100000));
            Publish(Item("emby-v1.1.0", Digest(_new)));
            Assert.True(await Update());
            Assert.Equal(_new, File.ReadAllBytes(_file));
            Assert.Equal(new[] { _file }, Directory.GetFiles(_folder));
        }

        [Fact]
        public async Task RefusesWithoutADigest()
        {
            Publish(Item("emby-v1.1.0"));
            await Refuses("no checksum");
            Assert.Single(_requests);
        }

        [Fact]
        public async Task RefusesAnotherDigest()
        {
            Publish(Item("emby-v1.1.0", Digest(_old)));
            await Refuses("doesn't match");
        }

        [Fact]
        public async Task RefusesAReleaseWithoutTheFile()
        {
            Publish(Item("emby-v1.1.0", Digest(_new), name: "Other.dll"));
            await Refuses("has no " + Updater.FileName);
        }

        [Theory]
        [InlineData("1.0.0.0", Updater.AssemblyName)]
        [InlineData("1.1.0.0", "Something.Else")]
        public async Task RefusesAFileThatIsNotThatVersion(string version, string name)
        {
            var wrong = Dll(version, name);
            _pages[Storage] = () => Answer(wrong);
            Publish(Item("emby-v1.1.0", Digest(wrong)));
            await Refuses("isn't that version");
        }

        [Fact]
        public async Task RefusesAFileThatIsNotADll()
        {
            var text = new byte[] { 1, 2, 3 };
            _pages[Storage] = () => Answer(text);
            Publish(Item("emby-v1.1.0", Digest(text)));
            await Refuses("isn't that version");
        }

        [Theory]
        [InlineData("https://example.com/a")]
        [InlineData("http://github.com/a")]
        public async Task OnlyFollowsRedirectsToGitHub(string address)
        {
            _pages[address] = () => Answer(_new);
            _pages[Download] = () => Redirect(address);
            Publish(Item("emby-v1.1.0", Digest(_new)));
            await Refuses("isn't GitHub's");
            Assert.DoesNotContain(_requests, x => x.RequestUri.ToString() == address);
        }

        [Fact]
        public async Task OnlyDownloadsFromGitHub()
        {
            Publish(Item("emby-v1.1.0", Digest(_new), "https://example.com/a"));
            await Refuses("isn't GitHub's");
            Assert.Single(_requests);
        }

        [Fact]
        public async Task StopsAfterManyRedirects()
        {
            _pages[Download] = () => Redirect(Download);
            Publish(Item("emby-v1.1.0", Digest(_new)));
            await Refuses("too many redirects");
        }

        [Fact]
        public async Task RefusesALargeFile()
        {
            var large = new byte[Updater.MaxFile + 1];
            _pages[Storage] = () => Answer(large);
            Publish(Item("emby-v1.1.0", Digest(large)));
            await Refuses("too large");
        }

        [Fact]
        public async Task OnlyLogsAnError()
        {
            await Refuses("error 404");
            _pages[Api + "1"] = () => throw new HttpRequestException("no network");
            await Refuses("no network");
            _pages[Api + "1"] = () => Answer(new byte[] { 1, 2, 3 });
            await Refuses("Couldn't update");
            _pages[Api + "1"] = () => throw new TaskCanceledException();
            await Refuses("too long");
        }

        [Fact]
        public async Task LeavesTheOldFileIfItCannotWrite()
        {
            Directory.CreateDirectory(_file + Updater.Temporary);
            Publish(Item("emby-v1.1.0", Digest(_new)));
            Assert.False(await Update());
            Assert.Single(_errors);
            Assert.Equal(_old, File.ReadAllBytes(_file));
        }

        [Fact]
        public async Task CanBeCancelled()
        {
            Publish(Item("emby-v1.1.0", Digest(_new)));
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => Update(new CancellationToken(true)));
            Assert.Equal(_old, File.ReadAllBytes(_file));
        }
    }
}
