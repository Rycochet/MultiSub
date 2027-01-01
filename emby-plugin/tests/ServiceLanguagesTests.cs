using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public sealed class ServiceLanguagesTests : HttpMessageHandler
    {
        private const string Answer = "{\"always\": [\"en\", \"zh\"], \"merged\": [\"en+zh\"], \"on_request\": [\"fr\", \"es\"], \"new\": 1}";

        private readonly string _file = Path.Combine(Path.GetTempPath(), Guid.NewGuid() + ".json");
        private readonly List<string> _urls = new();
        private readonly List<string> _errors = new();
        private readonly List<string> _infos = new();
        private string _reply = Answer;
        private HttpStatusCode _status = HttpStatusCode.OK;
        private bool _down;
        private bool _slow;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
        {
            _urls.Add(request.Method + " " + request.RequestUri);
            if (_down)
            {
                throw new HttpRequestException("refused");
            }
            await Task.Delay(_slow ? 5000 : 0, cancel);
            return new HttpResponseMessage(_status) { Content = new StringContent(_reply) };
        }

        protected override void Dispose(bool disposing)
        {
            File.Delete(_file);
            base.Dispose(disposing);
        }

        private ServiceLanguages Create() => new(this, TimeSpan.FromMilliseconds(200), _file, _infos.Add, _errors.Add);

        [Theory]
        [InlineData("subs:8080", "http://subs:8080/languages")]
        [InlineData("http://subs:8080/", "http://subs:8080/languages")]
        [InlineData("https://subs/x/play", "https://subs/x/languages")]
        public async Task ReadsTheList(string setting, string url)
        {
            var service = Create();
            Assert.Null(service.For(setting));
            Assert.True(await service.Refresh(setting));
            Assert.Equal("GET " + url, _urls.Single());
            var list = service.For(setting);
            Assert.Equal(new[] { "en", "zh" }, list.Always);
            Assert.Equal(new[] { "fr", "es" }, list.OnRequest);
            Assert.Equal("en+zh", list.Merged.Single());
            Assert.False(list.MergeOnRequest);
        }

        [Fact]
        public async Task KeepsTheLastListWhenItFails()
        {
            var service = Create();
            await service.Refresh("subs");
            foreach (var fail in new Action[]
            {
                () => _status = HttpStatusCode.InternalServerError,
                () => (_status, _reply) = (HttpStatusCode.OK, "<html>"),
                () => _slow = true,
                () => _down = true
            })
            {
                fail();
                Assert.False(await service.Refresh("subs"));
                Assert.False(await service.Refresh("subs"));
                Assert.Equal(2, service.For("subs").Always.Count);
            }
            Assert.Equal(4, _errors.Count); // Not again for the same problem
        }

        [Fact]
        public async Task KeepsTheListAfterARestart()
        {
            await Create().Refresh("subs");
            _down = true;
            var service = Create();
            Assert.Equal(new[] { "en", "zh" }, service.For("http://subs/").Always);
            Assert.False(File.Exists(_file + ".tmp"));
        }

        [Fact]
        public async Task ADifferentAddressHasNoListYet()
        {
            var service = Create();
            await service.Refresh("subs");
            Assert.Null(service.For("other"));
            Assert.Null(service.For(""));
            _reply = "{\"always\": [\"pt\"]}";
            await service.Refresh("other");
            Assert.Equal("pt", service.For("other").Always.Single());
            Assert.Null(service.For("subs"));
        }

        [Fact]
        public async Task OnlySaysWhenItChanges()
        {
            var service = Create();
            await service.Refresh("subs");
            await service.Refresh("subs");
            Assert.Single(_infos);
            _reply = "{\"always\": [\"en\"], \"on_request\": [\"de\"]}";
            await service.Refresh("subs");
            Assert.Equal(2, _infos.Count);
            Assert.Empty(service.For("subs").Merged);
            Assert.Equal("de", service.For("subs").OnRequest.Single());
        }

        [Theory]
        [InlineData("broken")]
        [InlineData("{}")]
        [InlineData("{\"address\": \"http://subs/languages\"}")]
        [InlineData("{\"address\": \"http://subs/languages\", \"answer\": \"broken\"}")]
        public async Task ABrokenFileIsReplaced(string content)
        {
            File.WriteAllText(_file, content);
            var service = Create();
            Assert.Null(service.For("subs"));
            Assert.True(await service.Refresh("subs"));
            Assert.NotNull(Create().For("subs"));
        }

        [Fact]
        public async Task DoesNothingWithoutAnAddress()
        {
            Assert.False(await Create().Refresh(""));
            Assert.Empty(_urls);
            Assert.Empty(_errors);
        }

        [Theory]
        [InlineData("")]
        [InlineData("[]")]
        [InlineData("{\"always\": \"en\"}")]
        [InlineData("{\"on_request\": [\"en\"]}")]
        public void OnlyTakesAList(string answer)
        {
            Assert.Null(LanguageList.Parse(answer));
        }

        [Fact]
        public void CleansTheList()
        {
            var list = LanguageList.Parse("{\"always\": [\"eng\", \"en\", 5, null, \"\"], \"merged\": [\"eng+pt\", \"en+pt\", \"en\", \"en+en\", 5], \"merge_on_request\": \"yes\", \"on_request\": [\"EN\", \"fre\", \"fr\"]}");
            Assert.Equal(new[] { "en" }, list.Always);
            Assert.Equal(new[] { "fr" }, list.OnRequest);
            Assert.Equal(new[] { "en+pt" }, list.Merged);
            Assert.False(list.MergeOnRequest);
        }

        [Fact]
        public void TheListGoesBeforeTheSettings()
        {
            var wanted = Wanted.From(LanguageList.Parse(Answer), "it, pt", false, "es,de,en", Pairs.Rows(new[] { "fr+en" }));
            Assert.Equal(new[] { "en", "zh" }, wanted.Normal);
            Assert.Equal(new[] { "en", "zh", "en+zh" }, wanted.Always);
            Assert.Equal(new[] { "es" }, wanted.OnRequest);
            Assert.Equal("en", wanted.Otherwise);
        }

        [Fact]
        public void AsksForThePairsThatCanBeMade()
        {
            var list = LanguageList.Parse(Answer.Replace("\"new\": 1", "\"merge_on_request\": true"));
            var rows = Pairs.Rows(new[] { "fr+en", "en+fr", "en+zh", "zh+en", "fr+es", "de+en" });
            Assert.Equal(new[] { "es", "fr+en", "en+fr", "zh+en", "fr+es" }, Wanted.From(list, "", false, "es", rows).OnRequest);
        }

        [Fact]
        public void UsesTheSettingsWithoutAList()
        {
            var wanted = Wanted.From(null, "it, pt", true, "es", Pairs.Rows(new[] { "fr+en" }));
            Assert.Equal(new[] { "it", "pt" }, wanted.Normal);
            Assert.Equal(new[] { "it", "pt", "en+zh" }, wanted.Always);
            Assert.Empty(wanted.OnRequest);
            Assert.Equal(new[] { "it" }, Wanted.From(null, "it", false, "", null).Always);
            Assert.Equal("it", wanted.Otherwise);
        }
    }
}
