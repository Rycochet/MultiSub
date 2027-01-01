using System.Linq;
using Xunit;

namespace Emby.Plugins.MultiSub.Tests
{
    public class PairsTests
    {
        // Like "fr+en, +" for a full and an empty row
        private static PairRow[] Rows(string text)
        {
            return text.Split(',').Select(x => x.Trim().Split('+')).Select(x => new PairRow { Top = x[0], Bottom = x[1] }).ToArray();
        }

        [Theory]
        [InlineData("+", "")]
        [InlineData("fr+en, +", "fr+en")]
        [InlineData("+, fre+eng, +, en+fr", "fr+en en+fr")]
        [InlineData("fr+, +en, en+en, fr+en, fr+en", "fr+en")]
        public void ReadsTheRowsThatCanBeUsed(string rows, string expected)
        {
            Assert.Equal(expected, string.Join(" ", Pairs.Read(Rows(rows))));
        }

        [Fact]
        public void ReadsMissingRows()
        {
            Assert.Empty(Pairs.Read(null));
            Assert.Empty(Pairs.Read(new[] { null, new PairRow { Top = null, Bottom = null } }));
            Assert.Null(Pairs.Problem(null));
        }

        [Fact]
        public void AlwaysHasOneEmptyRow()
        {
            Assert.Equal("", Pairs.Rows(new string[0]).Single().Top);
            var rows = Pairs.Rows(Pairs.Read(Pairs.Rows(new[] { "fr+en", "en+de" })));
            Assert.Equal(new[] { "fr+en", "en+de", "+" }, rows.Select(x => x.Top + "+" + x.Bottom));
        }

        [Theory]
        [InlineData("+", null)]
        [InlineData("fr+en, en+fr, +, +", null)]
        [InlineData("fr+en, de+", "German needs a second language")]
        [InlineData("+zh", "Chinese needs a second language")]
        [InlineData("fr+fr", "not French twice")]
        [InlineData("fr+en, en+zh, fre+eng", "French + English is there twice")]
        public void SaysWhatIsWrong(string rows, string expected)
        {
            var problem = Pairs.Problem(Rows(rows));
            Assert.Equal(expected == null, problem == null);
            Assert.Contains(expected ?? "", problem ?? "");
        }

        [Theory]
        [InlineData("fr+en", "fr+en")]
        [InlineData("FRE+pt-BR", "fr+pt")]
        [InlineData("en+eng", null)]
        [InlineData("en", null)]
        [InlineData("en+", null)]
        [InlineData("en+fr+de", null)]
        [InlineData(null, null)]
        public void ReadsAPair(string text, string expected) => Assert.Equal(expected, Pairs.Pair(text));
    }
}
