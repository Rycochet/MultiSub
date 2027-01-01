using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public class NoticeTests
    {
        [Theory]
        [InlineData(null, null, "en")]
        [InlineData("", "", "en")]
        [InlineData(null, "ita", "it")]
        [InlineData("fre", "ita", "fr")]
        [InlineData("und", null, "en")]
        public void PicksTheSubtitleLanguage(string subtitles, string audio, string expected)
        {
            Assert.Equal(expected, Notice.SubtitleLanguage(subtitles, audio, "en"));
        }

        [Theory]
        // Nothing chosen, so English
        [InlineData("Smart", "jpn", null, null, true)]
        [InlineData("Smart", "eng", null, null, false)]
        [InlineData("Smart", null, null, null, false)]
        [InlineData("Smart", "und", null, null, false)]
        // Their own language for the sound
        [InlineData("Smart", "eng", null, "ita", true)]
        [InlineData("Smart", "ita", null, "ita", false)]
        // Only a choice for subtitles
        [InlineData("Smart", "eng", "fre", null, true)]
        [InlineData("Smart", "fra", "fre", null, false)]
        // Understands English, but wants French subtitles for the rest
        [InlineData("Smart", "eng", "fre", "eng", false)]
        [InlineData("Smart", "jpn", "fre", "eng", true)]
        // The other settings
        [InlineData("Default", "jpn", null, null, true)]
        [InlineData("Default", "eng", null, null, false)]
        [InlineData("Always", "eng", null, null, true)]
        [InlineData("Always", null, null, null, true)]
        [InlineData("HearingImpaired", "eng", null, null, true)]
        [InlineData("None", "jpn", null, null, false)]
        [InlineData("OnlyForced", "jpn", null, null, false)]
        public void OnlyTellsPeopleWhoWantSubtitles(string mode, string sound, string subtitles, string audio, bool expected)
        {
            Assert.Equal(expected, Notice.Wants(mode, sound, subtitles, audio, "en"));
        }

        [Fact]
        public void SaysWhatElseWasRequested()
        {
            Assert.Equal("English subtitles are ready. Go back and press resume to use them. "
                + "Requested: Chinese, Portuguese, Italian, English + Chinese, French + English.",
                Notice.Text("en", false, new[] { "zh", "pt", "it", "en+zh", "fr+en" }));
            // In the language of the subtitles
            Assert.StartsWith("Sottotitoli pronti: Italiano. ", Notice.Text("it", false, new string[0]));
            Assert.EndsWith(" Demandés : Anglais, Français + Anglais.", Notice.Text("fr", false, new[] { "en", "fr", "fr+en" }));
            Assert.Equal("Untertitel", Notice.Title("de"));
            // There is no Swedish file
            Assert.Equal("Swedish subtitles are ready. Go back and press resume to use them.", Notice.Text("sv", false, new string[0]));
            Assert.Equal("Subtitles", Notice.Title("sv"));
            Assert.StartsWith("XYZ subtitles", Notice.Text("xyz", false, new[] { "xyz" }));
            Assert.Contains("Deutsch (grobe automatische Übersetzung)", Notice.Text("de", true, new string[0]));
            Assert.Equal("English subtitles are ready (rough automatic translation). Go back and press resume to use them.",
                Notice.Text("en", true, new string[0]));
        }
    }
}
