using System.Collections.Generic;
using System.Linq;

namespace Emby.Plugins.MultiSub
{
    /// <summary>Who to tell that new subtitles are ready, and what to say. Nothing here needs Emby.</summary>
    public static class Notice
    {
        private static readonly Dictionary<string, string> Names = (
            "ar Arabic,bg Bulgarian,bn Bengali,ca Catalan,cs Czech,cy Welsh,da Danish,de German,el Greek,en English,"
            + "es Spanish,et Estonian,eu Basque,fa Persian,fi Finnish,fr French,ga Irish,gl Galician,he Hebrew,hi Hindi,"
            + "hr Croatian,hu Hungarian,id Indonesian,is Icelandic,it Italian,ja Japanese,ka Georgian,kn Kannada,"
            + "ko Korean,lt Lithuanian,lv Latvian,mk Macedonian,ml Malayalam,mn Mongolian,mr Marathi,ms Malay,nl Dutch,"
            + "no Norwegian,pl Polish,pt Portuguese,ro Romanian,ru Russian,sk Slovak,sl Slovenian,sq Albanian,sr Serbian,"
            + "sv Swedish,ta Tamil,te Telugu,th Thai,tl Filipino,tr Turkish,uk Ukrainian,ur Urdu,vi Vietnamese,zh Chinese")
            .Split(',').ToDictionary(x => x.Substring(0, 2), x => x.Substring(3));

        /// <summary>The language someone wants subtitles in.</summary>
        public static string SubtitleLanguage(string subtitleChoice, string audioChoice, string otherwise)
        {
            return First(subtitleChoice, audioChoice, otherwise);
        }

        /// <summary>
        /// Whether someone's settings show subtitles for this sound. Emby's "Smart" does that if
        /// it isn't in their own language, which can't be known if the sound has no language.
        /// </summary>
        public static bool Wants(string mode, string sound, string subtitleChoice, string audioChoice, string otherwise)
        {
            switch (mode)
            {
                case "None":
                case "OnlyForced":
                    return false;
                case "Always":
                case "HearingImpaired":
                    return true;
                default:
                    sound = Missing.Language(sound);
                    return sound.Length > 0 && sound != First(audioChoice, subtitleChoice, otherwise);
            }
        }

        /// <summary>The message is in the language of the subtitles, or in English if there is no file for it.</summary>
        public static string Text(string language, bool rough, IEnumerable<string> requested)
        {
            var shownIn = ShownIn(language);
            var others = requested.Where(x => x != language).Select(x => Texts.Name(x, shownIn)).ToList();
            return Texts.In(shownIn, rough ? "messageRough" : "messageReady", Texts.Name(language, shownIn))
                + (others.Count > 0 ? " " + Texts.In(shownIn, "messageRequested", string.Join(", ", others)) : "");
        }

        public static string Title(string language) => Texts.In(ShownIn(language), "messageTitle");

        private static string ShownIn(string language) => Texts.Find(language) ?? "en";

        /// <summary>The languages that have a name here, with English first.</summary>
        public static IEnumerable<string> Known => Names.Keys.OrderBy(x => x != "en").ThenBy(x => Names[x]);

        /// <summary>The English name of a language, or both of a merged pair.</summary>
        public static string Name(string language)
        {
            return language.Contains("+") ? string.Join(" + ", language.Split('+').Select(Name))
                : Names.TryGetValue(language, out var name) ? name : language.ToUpperInvariant();
        }

        private static string First(params string[] codes)
        {
            return codes.Select(Missing.Language).FirstOrDefault(x => x.Length > 0) ?? "";
        }
    }
}
