using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public class SenderTests : HttpMessageHandler
    {
        private readonly List<(string Url, string Body)> _requests = new();
        private readonly List<string> _errors = new();
        private Func<CancellationToken, Task<HttpStatusCode>> _answer = _ => Task.FromResult(HttpStatusCode.OK);
        private DateTime _now = new(2020, 1, 1);
        private string _reply = "{}";

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
        {
            var body = await request.Content.ReadAsStringAsync(cancel);
            lock (_requests)
            {
                _requests.Add((request.RequestUri.ToString(), body));
            }
            return new HttpResponseMessage(await _answer(cancel)) { Content = new StringContent(_reply) };
        }

        private Sender Create() => new(this, TimeSpan.FromMilliseconds(200), () => _now, _ => { }, _errors.Add);

        [Fact]
        public async Task OnlySendsTheExtraLanguagesThatAreNew()
        {
            _reply = "{\"requested\": [\"fr\"], \"unsupported\": [\"sv\"]}";
            var sender = Create();
            Assert.True(await sender.Send("subs", "/a", "de", new[] { "de" }));
            Assert.True(await sender.Send("subs", "/a", "de, fr, sv", new[] { "de", "fr", "sv" }));
            Assert.False(await sender.Send("subs", "/a", "de, fr", new[] { "de", "fr" }));
            var sent = JsonDocument.Parse(_requests.Last().Body).RootElement.GetProperty("languages");
            Assert.Equal(new[] { "fr", "sv" }, sent.EnumerateArray().Select(x => x.GetString()));
            Assert.True(sender.WasRequested("/a", "fr"));
            Assert.False(sender.WasRequested("/a", "sv"));
        }

        [Fact]
        public async Task SendsPairsOnTheirOwn()
        {
            _reply = "{\"requested\": [\"de\", \"fr+en\"], \"unsupported\": [\"sv+en\"]}";
            var sender = Create();
            Assert.True(await sender.Send("subs", "/a", "", new[] { "de", "fr+en", "sv+en" }));
            var sent = JsonDocument.Parse(_requests[0].Body).RootElement;
            Assert.Equal("[\"de\"]", sent.GetProperty("languages").GetRawText());
            Assert.Equal(new[] { "fr+en", "sv+en" }, sent.GetProperty("merged").EnumerateArray().Select(x => x.GetString()));
            Assert.True(sender.WasRequested("/a", "fr+en"));
            Assert.False(sender.WasRequested("/a", "sv+en"));
            Assert.False(await sender.Send("subs", "/a", "", new[] { "fr+en" }));
            Assert.True(await sender.Send("subs", "/a", "", new[] { "fr+en", "en+fr" }));
            sent = JsonDocument.Parse(_requests[1].Body).RootElement;
            Assert.Equal("en+fr", sent.GetProperty("merged").EnumerateArray().Single().GetString());
            Assert.False(sent.TryGetProperty("languages", out _));
        }

        [Fact]
        public async Task SendsTheMessage()
        {
            Assert.True(await Create().Send("http://subs:8080/", "/data/tv/Amélie \"1\".mkv", "en"));
            Assert.Equal("http://subs:8080/play", _requests.Single().Url);
            var body = JsonDocument.Parse(_requests[0].Body).RootElement;
            Assert.Equal("/data/tv/Amélie \"1\".mkv", body.GetProperty("file").GetString());
            Assert.Equal("play", body.GetProperty("event").GetString());
            Assert.Equal("emby", body.GetProperty("source").GetString());
            Assert.Equal(3, body.EnumerateObject().Count());
        }

        [Fact]
        public async Task DoesNotRepeatForAWhile()
        {
            var sender = Create();
            await sender.Send("subs", "/a", "en");
            Assert.True(sender.WasAccepted("/a"));
            Assert.False(sender.WasAccepted("/b"));
            Assert.False(sender.WasAccepted(null));
            _now += TimeSpan.FromMinutes(9);
            Assert.False(await sender.Send("subs", "/a", "en"));
            Assert.True(await sender.Send("subs", "/b", "en"));
            _now += TimeSpan.FromMinutes(1);
            Assert.True(await sender.Send("subs", "/a", "en"));
            Assert.Equal(3, _requests.Count);
        }

        [Fact]
        public async Task AsksForAnExtraLanguage()
        {
            _reply = "{\"queued\": \"/a\", \"requested\": [\"de\"], \"unsupported\": []}";
            var sender = Create();
            Assert.True(await sender.Send("subs", "/a", "en", new[] { "de" }));
            var body = JsonDocument.Parse(_requests.Single().Body).RootElement;
            Assert.Equal("de", body.GetProperty("languages").EnumerateArray().Single().GetString());
            Assert.True(sender.WasRequested("/a", "de"));
            Assert.False(sender.WasRequested("/a", "fr"));
            Assert.False(sender.WasRequested("/b", "de"));
        }

        [Fact]
        public async Task AnExtraLanguageIsSentAfterTheFileWas()
        {
            var sender = Create();
            Assert.True(await sender.Send("subs", "/a", "en"));
            Assert.True(await sender.Send("subs", "/a", "en, de", new[] { "de" }));
            Assert.False(await sender.Send("subs", "/a", "en, de", new[] { "de" }));
            Assert.True(await sender.Send("subs", "/a", "en, fr", new[] { "fr" }));
            Assert.False(await sender.Send("subs", "/a", "en"));
            Assert.Equal(3, _requests.Count);
        }

        [Theory]
        [InlineData("{\"queued\": \"/a\"}")]
        [InlineData("{\"requested\": [], \"unsupported\": [\"sv\"]}")]
        [InlineData("{\"requested\": \"sv\"}")]
        [InlineData("[]")]
        [InlineData("not json")]
        [InlineData("")]
        public async Task OnlyCountsAsRequestedIfTheServiceSaysSo(string reply)
        {
            _reply = reply;
            var sender = Create();
            Assert.True(await sender.Send("subs", "/a", "en, sv", new[] { "sv" }));
            Assert.False(sender.WasRequested("/a", "sv"));
            Assert.True(sender.WasAccepted("/a"));
            Assert.Empty(_errors);
        }

        [Fact]
        public async Task AnExtraLanguageIsTriedAgainAfterAnError()
        {
            _answer = _ => Task.FromResult(HttpStatusCode.InternalServerError);
            var sender = Create();
            await sender.Send("subs", "/a", "en, de", new[] { "de" });
            await sender.Send("subs", "/a", "en, de", new[] { "de" });
            await sender.Send("subs", "/a", "en");
            Assert.Equal(3, _requests.Count);
        }

        [Fact]
        public async Task SendsOnceWhenStartedTogether()
        {
            var sender = Create();
            await Task.WhenAll(Enumerable.Range(0, 20).Select(_ => Task.Run(() => sender.Send("subs", "/a", "en"))));
            Assert.Single(_requests);
        }

        [Theory]
        [InlineData(HttpStatusCode.InternalServerError, 2)]
        [InlineData(HttpStatusCode.Redirect, 2)]
        [InlineData(HttpStatusCode.BadRequest, 1)]
        public async Task OnlyRepeatsErrorsThatCanPass(HttpStatusCode code, int requests)
        {
            _answer = _ => Task.FromResult(code);
            var sender = Create();
            Assert.False(await sender.Send("subs", "/a", "en"));
            Assert.False(await sender.Send("subs", "/a", "en"));
            Assert.False(sender.WasAccepted("/a"));
            Assert.Equal(requests, _requests.Count);
            Assert.Contains(((int)code).ToString(), _errors[0]);
        }

        [Fact]
        public async Task SurvivesASlowOrMissingService()
        {
            _answer = async cancel => { await Task.Delay(10000, cancel); return HttpStatusCode.OK; };
            var sender = Create();
            Assert.False(await sender.Send("subs", "/a", "en"));
            _answer = _ => throw new HttpRequestException("refused");
            Assert.False(await sender.Send("subs", "/a", "en"));
            Assert.Equal(2, _errors.Count);
            Assert.Contains("too long", _errors[0]);
            Assert.Contains("refused", _errors[1]);
        }

        [Theory]
        [InlineData("subs:8080", "http://subs:8080/play")]
        [InlineData(" https://subs/base/ ", "https://subs/base/play")]
        [InlineData("http://subs:8080/play", "http://subs:8080/play")]
        [InlineData("", null)]
        [InlineData(null, null)]
        [InlineData("file:///etc", null)]
        [InlineData("http://", null)]
        public void ReadsTheAddress(string setting, string expected)
        {
            Assert.Equal(expected, Sender.Address(setting)?.ToString());
        }
    }
}
