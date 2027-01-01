using System.Collections.Generic;
using System.Linq;

namespace Emby.Plugins.MultiSub
{
    /// <summary>A row of the merged subtitles in the settings. One without languages is for adding a pair.</summary>
    public class PairRow
    {
        public string Top { get; set; } = "";

        public string Bottom { get; set; } = "";
    }

    /// <summary>
    /// Merged subtitles, written as "fr+en" with the top language first. The other way around is
    /// a different one. Nothing here needs Emby.
    /// </summary>
    public static class Pairs
    {
        /// <summary>The pair with two letter codes, or null if it isn't two different languages.</summary>
        public static string Pair(string top, string bottom)
        {
            top = Missing.Language(top);
            bottom = Missing.Language(bottom);
            return top.Length > 0 && bottom.Length > 0 && top != bottom ? top + "+" + bottom : null;
        }

        public static string Pair(string text)
        {
            var parts = (text ?? "").Split('+');
            return parts.Length == 2 ? Pair(parts[0], parts[1]) : null;
        }

        /// <summary>The pairs in the rows, without any that can't be used.</summary>
        public static List<string> Read(IEnumerable<PairRow> rows)
        {
            return Used(rows).Select(x => Pair(x.Top, x.Bottom)).Where(x => x != null).Distinct().ToList();
        }

        /// <summary>A row for each pair, and an empty one to add another.</summary>
        public static List<PairRow> Rows(IEnumerable<string> pairs)
        {
            return pairs.Select(x => x.Split('+')).Select(x => new PairRow { Top = x[0], Bottom = x[1] })
                .Concat(new[] { new PairRow() }).ToList();
        }

        /// <summary>What is wrong with the rows, or null if they can be saved.</summary>
        public static string Problem(IEnumerable<PairRow> rows, ICollection<string> always = null)
        {
            var seen = new HashSet<string>();
            foreach (var row in Used(rows))
            {
                var top = Missing.Language(row.Top);
                var bottom = Missing.Language(row.Bottom);
                var pair = top + "+" + bottom;
                if (top.Length == 0 || bottom.Length == 0)
                {
                    return Texts.Get("oneLanguage", Texts.Name(top + bottom));
                }
                if (top == bottom)
                {
                    return Texts.Get("sameLanguage", Texts.Name(top));
                }
                if (always != null && always.Contains(pair))
                {
                    return Texts.Get("pairAlways", Texts.Name(pair));
                }
                if (!seen.Add(pair))
                {
                    return Texts.Get("pairTwice", Texts.Name(pair));
                }
            }
            return null;
        }

        private static IEnumerable<PairRow> Used(IEnumerable<PairRow> rows)
        {
            return (rows ?? new PairRow[0])
                .Where(x => x != null && (Missing.Language(x.Top).Length > 0 || Missing.Language(x.Bottom).Length > 0));
        }
    }
}
