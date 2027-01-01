using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public class MissingTests
    {
        private static readonly string[] Wanted = { "en", "zh", "pt", "it", "en+zh" };

        private static Subtitle Sub(string language, string title = null, string codec = "srt", bool forced = false, string path = null)
        {
            return new Subtitle { Language = language, Title = title, Codec = codec, Forced = forced, Path = path };
        }

        private static string Find(params Subtitle[] subtitles)
        {
            return string.Join(" ", Missing.Find(subtitles, Wanted));
        }

        [Fact]
        public void EverythingIsMissingWithoutSubtitles() => Assert.Equal("en zh pt it en+zh", Find());

        [Fact]
        public void NothingIsMissing()
        {
            Assert.Equal("", Find(Sub("en"), Sub("zh-CN"), Sub("pt"), Sub("it"), Sub("en", "en+zh")));
        }

        [Fact]
        public void ThreeLetterCodesCount()
        {
            Assert.Equal("en+zh", Find(Sub("eng", codec: "subrip"), Sub("chi", codec: "ass"), Sub("por"), Sub("ita")));
        }

        [Fact]
        public void MergedIsNotEnglish()
        {
            Assert.Equal("en zh pt it", Find(Sub("en", "en+zh", path: "/data/movies/A (2000)/A (2000).en-zh.en+zh.srt")));
        }

        [Fact]
        public void EnglishAndChineseAreNotMerged() => Assert.Equal("pt it en+zh", Find(Sub("en"), Sub("zh")));

        [Fact]
        public void OnlyTheSamePairInTheSameOrderCounts()
        {
            var have = new[] { Sub("fr", "fr+en", path: "/data/tv/A.fr-en.fr+en.srt"), Sub("eng") };
            Assert.Equal(new[] { "en+fr", "fr+de", "fr" }, Missing.Find(have, new[] { "fr+en", "en+fr", "fr+de", "fr", "en" }));
        }

        [Theory]
        // Merged, by its title or only its name
        [InlineData("en", "en+zh", "srt", null, "en+zh")]
        [InlineData("en", null, "srt", "/data/tv/A.en-zh.en+zh.srt", "en+zh")]
        [InlineData("en", "English (en+zh)", "srt", null, "en+zh")]
        [InlineData("en", "en+ja", "srt", null, "en+ja")]
        [InlineData("zh", "zh+en", "srt", null, "zh+en")]
        [InlineData("fr", "FRE+eng", "srt", null, "fr+en")]
        [InlineData("fr", null, "srt", "/data/tv/A.fr-en.fr+en.srt", "fr+en")]
        [InlineData("en", "en+eng", "srt", null, "")]
        // A + in the name of the film doesn't make it merged
        [InlineData("en", null, "srt", "/data/movies/Me+you.en.srt", "en")]
        [InlineData("en", "Romeo+Juliet", "srt", "/data/movies/Romeo+Juliet.srt", "en")]
        // SDH is a full subtitle, parts aren't
        [InlineData("eng", "English (SDH)", "subrip", null, "en")]
        [InlineData("eng", "Forced", "subrip", null, "")]
        [InlineData("eng", "Signs & Songs", "ass", null, "")]
        [InlineData("eng", "Full Subtitles + Signs", "ass", null, "en")]
        [InlineData("eng", "Director's Commentary", "subrip", null, "")]
        // Pictures
        [InlineData("eng", null, "PGSSUB", null, "")]
        [InlineData("eng", null, "DVDSUB", null, "")]
        [InlineData("eng", null, "mov_text", null, "en")]
        // Chinese
        [InlineData("chi", null, "subrip", null, "zh")]
        [InlineData("zho", "Simplified", "subrip", null, "zh")]
        [InlineData("chi", "Traditional", "subrip", null, "")]
        [InlineData("chi", "繁體中文", "subrip", null, "")]
        [InlineData("chi", "Simplified & Traditional", "subrip", null, "zh")]
        [InlineData("zh-TW", null, "srt", null, "")]
        [InlineData("zh_Hant", null, "srt", null, "")]
        [InlineData("zh-Hans", null, "srt", null, "zh")]
        // Other languages
        [InlineData("pt-br", null, "srt", null, "pt")]
        [InlineData("POR", "Brazilian Portuguese", "srt", null, "pt")]
        [InlineData("spa", null, "srt", null, "es")]
        [InlineData("und", null, "srt", null, "")]
        [InlineData(null, null, "srt", null, "")]
        [InlineData("en", null, null, null, "en")]
        public void CountsAs(string language, string title, string codec, string path, string expected)
        {
            Assert.Equal(expected, Missing.CountsAs(Sub(language, title, codec, false, path)));
        }

        [Fact]
        public void ForcedDoesNotCount()
        {
            Assert.Equal("en zh pt it en+zh", Find(Sub("en", forced: true), Sub("ita", forced: true)));
            Assert.Equal("zh pt it en+zh", Find(Sub("en", forced: true), Sub("eng")));
        }

        [Fact]
        public void ReadsTheLanguagesSetting()
        {
            Assert.Equal(new[] { "en", "zh", "pt", "xyz" }, Missing.Languages(" eng, zh;chi\nPT  pt-BR,,xyz"));
            Assert.Empty(Missing.Languages(null));
            Assert.Empty(Missing.Languages(" , "));
        }

        [Theory]
        [InlineData(null, "1 3")] // Not saved yet, so movies and TV
        [InlineData("", "")] // Saved with none
        [InlineData("2", "2")]
        [InlineData("3, 1,", "3 1")]
        public void UsesTheChosenLibraries(string setting, string expected)
        {
            var types = new Dictionary<string, string>
            {
                ["1"] = "movies", ["2"] = null, ["3"] = "tvshows", ["4"] = "music", ["5"] = "homevideos"
            };
            Assert.Equal(expected, string.Join(" ", Missing.Libraries(setting, types)));
        }

        [Theory]
        [InlineData("/data/tv/A.mkv", true)]
        [InlineData("D:\\TV\\A.mkv", true)]
        [InlineData("http://example.com/A.mkv", false)]
        [InlineData("", false)]
        [InlineData(null, false)]
        public void OnlySendsFiles(string path, bool expected) => Assert.Equal(expected, Missing.IsFile(path));
    }
}
