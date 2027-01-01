using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.Linq;
using System.Text.RegularExpressions;
using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public class TextsTests : IDisposable
    {
        private readonly CultureInfo _before = CultureInfo.CurrentUICulture;

        public void Dispose()
        {
            CultureInfo.CurrentUICulture = _before;
            Texts.Server = () => null;
        }

        [Fact]
        public void HasEveryLanguage()
        {
            Assert.Equal("ar bn de en es fa fr hi it ja ko mr pt ru ta te tr ur vi zh-Hans zh-Hant".Split(' '),
                Texts.Languages.OrderBy(x => x, StringComparer.Ordinal));
        }

        public static IEnumerable<object[]> All => Texts.Languages.Select(x => new object[] { x });

        [Theory]
        [MemberData(nameof(All))]
        public void HasEveryText(string language)
        {
            var english = Texts.File("en");
            var texts = Texts.File(language);
            Assert.Equal(english.Keys, texts.Keys);
            foreach (var key in english.Keys)
            {
                Assert.False(string.IsNullOrWhiteSpace(texts[key]), key);
                Assert.True(language == "en" || texts[key] != english[key], key + " is still in English");
                // The same values, padlocks, addresses and titles
                foreach (var part in new[] { @"\{\d\}", Texts.Lock.Trim(), "http://multisub:8080", "/play", @"en\+zh" })
                {
                    Assert.True(Regex.Matches(english[key], part).Count == Regex.Matches(texts[key], part).Count, key + ": " + part);
                }
                string.Format(texts[key], "x");
            }
        }

        [Theory]
        [InlineData("en-us", "en")]
        [InlineData("de-AT", "de")]
        [InlineData("pt-BR", "pt")]
        [InlineData("zh", "zh-Hans")]
        [InlineData("zh-CN", "zh-Hans")]
        [InlineData("zh-Hans-HK", "zh-Hans")]
        [InlineData("zh-TW", "zh-Hant")]
        [InlineData("zh_hk", "zh-Hant")]
        [InlineData("zh-Hant", "zh-Hant")]
        [InlineData("sv", null)]
        [InlineData("", null)]
        [InlineData(null, null)]
        public void FindsTheFile(string culture, string expected)
        {
            Assert.Equal(expected, Texts.Find(culture));
        }

        [Theory]
        [InlineData("fr-FR", "de", "fr")]
        [InlineData("sv-SE", "de", "de")]
        [InlineData("sv-SE", "sv", "en")]
        [InlineData("", null, "en")]
        public void UsesThePageThenTheServer(string page, string server, string expected)
        {
            CultureInfo.CurrentUICulture = new CultureInfo(page);
            Texts.Server = () => server;
            Assert.Equal(expected, Texts.Current);
        }

        [Fact]
        public void NamesLanguages()
        {
            CultureInfo.CurrentUICulture = new CultureInfo("de");
            Assert.Equal("Französisch + Englisch", Texts.Name("fr+en"));
            Assert.Equal("XYZ", Texts.Name("xyz"));
            Assert.Equal("de", CultureInfo.CurrentUICulture.Name);
            Assert.Equal("French", Texts.Name("fr", "en"));
            Assert.Equal("Anglais", Texts.Name("en", "fr"));
        }

        private class Options
        {
            [Name("address")]
            [Help("addressHelp")]
            public string Address { get; set; } = "x";
        }

        [Fact]
        public void SettingsFollowTheLanguage()
        {
            TypeDescriptor.AddProvider(new FreshTexts(), typeof(Options));
            foreach (var language in new[] { "en", "de", "ar", "en" })
            {
                CultureInfo.CurrentUICulture = new CultureInfo(language);
                var options = new Options();
                var property = TypeDescriptor.GetProperties(options)["Address"];
                Assert.Equal(Texts.In(language, "address"), property.DisplayName);
                Assert.Equal(Texts.In(language, "addressHelp"), property.Description);
                Assert.Equal(Texts.In(language, "addressHelp"), TypeDescriptor.GetProperties(typeof(Options))["Address"].Description);
                Assert.Equal("x", property.GetValue(options));
            }
        }

        [Fact]
        public void KeepsLockedLanguagesOutOfTheChoices()
        {
            Assert.Equal(new[] { "fr" }, Wanted.Chosen("en,zh,fr", "en,zh", ""));
            // Someone unticked a locked one
            Assert.Empty(Wanted.Chosen("zh", "en,zh", ""));
            // Chosen before it was locked
            Assert.Equal(new[] { "it", "fr" }, Wanted.Chosen("en,fr,it", "en,fr", "fr,es"));
        }

        [Fact]
        public void SaysThatAPairIsAlwaysMade()
        {
            CultureInfo.CurrentUICulture = new CultureInfo("en");
            var rows = new List<PairRow> { new PairRow { Top = "en", Bottom = "zh" } };
            Assert.Equal("Your service already makes English + Chinese for every video.", Pairs.Problem(rows, new[] { "en+zh" }));
            Assert.Null(Pairs.Problem(rows, new[] { "zh+en" }));
        }
    }
}
