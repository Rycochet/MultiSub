using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;

namespace Emby.Plugins.MultiSub
{
    /// <summary>A subtitle as Emby describes it.</summary>
    public class Subtitle
    {
        public string Language;
        public string Title;
        public string Codec;
        public string Path;
        public bool Forced;
    }

    /// <summary>Works out which subtitles a video doesn't have. Nothing here needs Emby.</summary>
    public static class Missing
    {
        /// <summary>The merged English and Chinese subtitle, as in its title. The top language is first.</summary>
        public const string Merged = "en+zh";

        // Three letter codes (both kinds) to the two letter ones that the settings use
        private static readonly Dictionary<string, string> Codes = (
            "eng en,jpn ja,kor ko,fre fr,fra fr,ger de,deu de,spa es,ita it,por pt,pob pt,pb pt,chi zh,zho zh,"
            + "cmn zh,rus ru,hin hi,dut nl,nld nl,swe sv,nor no,nob no,nno no,nb no,nn no,dan da,fin fi,pol pl,"
            + "tur tr,tha th,ara ar,heb he,cze cs,ces cs,hun hu,gre el,ell el,rum ro,ron ro,ukr uk,vie vi,"
            + "ind id,per fa,fas fa,tam ta,tel te,mal ml,kan kn,mar mr,ben bn,urd ur,tgl tl,fil tl,est et,"
            + "lit lt,lav lv,ice is,isl is,wel cy,cym cy,bul bg,srp sr,hrv hr,slo sk,slk sk,slv sl,alb sq,"
            + "sqi sq,cat ca,may ms,msa ms,geo ka,kat ka,mon mn,gle ga,baq eu,eus eu,mac mk,mkd mk,glg gl")
            .Split(',').Select(x => x.Split(' ')).ToDictionary(x => x[0], x => x[1]);

        private static readonly HashSet<string> TraditionalCodes = new HashSet<string>
        {
            "zh-hant", "zh-tw", "zh-hk", "zh-mo", "chi-hant", "zho-hant"
        };

        // From the disc as pictures, so there is no text to translate or merge
        private static readonly HashSet<string> PictureCodecs = new HashSet<string>
        {
            "pgssub", "hdmv_pgs_subtitle", "pgs", "sup", "dvdsub", "dvd_subtitle", "vobsub", "sub", "idx",
            "dvbsub", "dvb_subtitle", "xsub"
        };

        private const RegexOptions IgnoreCase = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
        private static readonly Regex Pair = new Regex(@"(?<=^|[\s.(\[])[a-z]{2,3}\+[a-z]{2,3}(?=$|[\s.)\]])", IgnoreCase);
        private static readonly Regex Partial = new Regex(@"\b(forced|signs?|songs?|commentary)\b", IgnoreCase);
        private static readonly Regex Complete = new Regex(@"\b(full|dialog(ue)?)\b", IgnoreCase);
        private static readonly Regex Traditional = new Regex(@"\btraditional\b|\bhant\b|繁", IgnoreCase);
        private static readonly Regex Simplified = new Regex(@"\bsimplified\b|\bhans\b|简|簡", IgnoreCase);

        /// <summary>The two letter code of a language, without its region. Empty if there is none.</summary>
        public static string Language(string code)
        {
            code = (code ?? "").Trim().ToLowerInvariant().Replace('_', '-').Split('-')[0];
            if (code == "und" || code == "mul" || code == "zxx")
            {
                return "";
            }
            return Codes.TryGetValue(code, out var two) ? two : code;
        }

        /// <summary>Reads the languages from the settings, separated by commas, spaces or lines.</summary>
        public static List<string> Languages(string setting)
        {
            return (setting ?? "").Split(new[] { ',', ';', ' ', '\t', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)
                .Select(Language).Where(x => x.Length > 0).Distinct().ToList();
        }

        /// <summary>
        /// What a subtitle counts as: a language, two like "en+zh" for a merged one, or empty if
        /// it isn't a full subtitle that can be used.
        /// </summary>
        public static string CountsAs(Subtitle subtitle)
        {
            var title = subtitle.Title ?? "";
            var name = FileName(subtitle.Path);
            // Emby only sees the first language of a merged file, so this has to be first
            var pair = Pair.Match(title);
            pair = pair.Success ? pair : Pair.Match(name);
            if (pair.Success)
            {
                return Pairs.Pair(pair.Value) ?? "";
            }
            if (subtitle.Forced
                || Partial.IsMatch(title) && !Complete.IsMatch(title)
                || PictureCodecs.Contains((subtitle.Codec ?? "").ToLowerInvariant()))
            {
                return "";
            }
            var language = Language(subtitle.Language);
            if (language == "zh" && IsTraditional(subtitle.Language, title))
            {
                return "";
            }
            return language;
        }

        /// <summary>The wanted languages and pairs that aren't there, in the same order.</summary>
        public static List<string> Find(IEnumerable<Subtitle> subtitles, IEnumerable<string> wanted)
        {
            var have = new HashSet<string>(subtitles.Select(CountsAs));
            return wanted.Where(x => !have.Contains(x)).ToList();
        }

        /// <summary>
        /// The IDs of the libraries to use. Without a setting (null) that is every movie and TV
        /// library, but once it's saved only the chosen ones, which can be none.
        /// </summary>
        public static List<string> Libraries(string setting, IEnumerable<KeyValuePair<string, string>> typesById)
        {
            return setting == null
                ? typesById.Where(x => x.Value == "movies" || x.Value == "tvshows").Select(x => x.Key).ToList()
                : setting.Split(',').Select(x => x.Trim()).Where(x => x.Length > 0).ToList();
        }

        /// <summary>Whether it's a file, and not a stream from somewhere else.</summary>
        public static bool IsFile(string path)
        {
            return !string.IsNullOrEmpty(path) && !path.Contains("://");
        }

        private static bool IsTraditional(string code, string title)
        {
            code = (code ?? "").Trim().ToLowerInvariant().Replace('_', '-');
            return TraditionalCodes.Any(x => code == x || code.StartsWith(x + "-", StringComparison.Ordinal))
                || Traditional.IsMatch(title) && !Simplified.IsMatch(title);
        }

        // Only the end of the name, as a title of a film could have a + in it
        private static string FileName(string path)
        {
            var parts = (path ?? "").Split('/', '\\').Last().Split('.');
            return parts.Length > 2 ? parts[parts.Length - 2] : "";
        }
    }
}
