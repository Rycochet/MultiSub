using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text.Json;
using System.Threading.Tasks;

namespace Emby.Plugins.MultiSub
{
    /// <summary>What a subtitle service says that it can make.</summary>
    public class LanguageList
    {
        /// <summary>Made for every video.</summary>
        public List<string> Always = new List<string>();

        /// <summary>The merged pairs that are made for every video.</summary>
        public List<string> Merged = new List<string>();

        /// <summary>Can be asked for.</summary>
        public List<string> OnRequest = new List<string>();

        /// <summary>Whether any two of these languages can be asked for as a merged pair.</summary>
        public bool MergeOnRequest;

        /// <summary>The languages that a pair can be made of.</summary>
        public IEnumerable<string> ForPairs => MergeOnRequest ? Always.Concat(OnRequest) : new string[0];

        /// <summary>Reads the service's answer, or returns null if it isn't a list of languages.</summary>
        public static LanguageList Parse(string answer)
        {
            try
            {
                using (var json = JsonDocument.Parse(answer))
                {
                    var root = json.RootElement;
                    if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("always", out var always)
                        || always.ValueKind != JsonValueKind.Array)
                    {
                        return null;
                    }
                    var list = new LanguageList
                    {
                        Always = Codes(root, "always").Select(Missing.Language).Where(x => x.Length > 0).Distinct().ToList(),
                        Merged = Codes(root, "merged").Select(Pairs.Pair).Where(x => x != null).Distinct().ToList(),
                        MergeOnRequest = root.TryGetProperty("merge_on_request", out var merge) && merge.ValueKind == JsonValueKind.True
                    };
                    list.OnRequest = Codes(root, "on_request").Select(Missing.Language)
                        .Where(x => x.Length > 0 && !list.Always.Contains(x)).Distinct().ToList();
                    return list;
                }
            }
            catch (JsonException)
            {
                return null;
            }
        }

        private static List<string> Codes(JsonElement root, string name)
        {
            return root.TryGetProperty(name, out var values) && values.ValueKind == JsonValueKind.Array
                ? values.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(x => x.GetString()).ToList()
                : new List<string>();
        }
    }

    /// <summary>
    /// Keeps the list of languages from the service, also in a file so that it's still there after
    /// a restart. Nothing here needs Emby, and it never throws.
    /// </summary>
    public class ServiceLanguages
    {
        private readonly HttpClient _http;
        private readonly string _file;
        private readonly Action<string> _info;
        private readonly Action<string> _error;
        private readonly object _lock = new object();
        private string _address;
        private string _answer;
        private LanguageList _list;
        private string _problem;

        public ServiceLanguages(HttpMessageHandler handler, TimeSpan timeout, string file, Action<string> info, Action<string> error)
        {
            _http = new HttpClient(handler) { Timeout = timeout };
            _file = file;
            _info = info;
            _error = error;
            Load();
        }

        /// <summary>The last list that this service gave, or null if it never did.</summary>
        public LanguageList For(string setting)
        {
            var address = Address(setting)?.ToString();
            lock (_lock)
            {
                return address != null && address == _address ? _list : null;
            }
        }

        /// <summary>Reads the list again, and keeps the last one if that doesn't work.</summary>
        public async Task<bool> Refresh(string setting)
        {
            var uri = Address(setting);
            if (uri == null)
            {
                return false;
            }
            string problem;
            try
            {
                using (var response = await _http.GetAsync(uri).ConfigureAwait(false))
                {
                    var answer = await response.Content.ReadAsStringAsync().ConfigureAwait(false);
                    var found = response.StatusCode == HttpStatusCode.OK;
                    var list = found ? LanguageList.Parse(answer) : null;
                    if (list != null)
                    {
                        Keep(uri.ToString(), answer, list);
                        return true;
                    }
                    problem = found ? "The subtitle service's answer isn't a list of languages"
                        : "The subtitle service has no list of languages (" + (int)response.StatusCode + ")";
                }
            }
            catch (Exception error)
            {
                problem = "Couldn't read the languages of the subtitle service: " + (error is OperationCanceledException
                    ? "it took too long to answer" : error.GetBaseException().Message);
            }
            lock (_lock)
            {
                // It's tried again and again, so only say it once
                if (problem == _problem)
                {
                    return false;
                }
                _problem = problem;
            }
            _error(problem);
            return false;
        }

        private static Uri Address(string setting)
        {
            var play = Sender.Address(setting)?.ToString();
            return play == null ? null : new Uri(play.Substring(0, play.Length - "play".Length) + "languages");
        }

        private void Keep(string address, string answer, LanguageList list)
        {
            lock (_lock)
            {
                _problem = null;
                if (address == _address && answer == _answer)
                {
                    return;
                }
                _address = address;
                _answer = answer;
                _list = list;
                try
                {
                    File.WriteAllText(_file + ".tmp", JsonSerializer.Serialize(new Dictionary<string, string>
                    {
                        ["address"] = address,
                        ["answer"] = answer
                    }));
                    File.Copy(_file + ".tmp", _file, true);
                    File.Delete(_file + ".tmp");
                }
                catch (Exception error)
                {
                    _error("Couldn't save the languages of the subtitle service: " + error.Message);
                }
            }
            _info("The subtitle service always makes "
                + string.Join(", ", list.Always.Concat(list.Merged))
                + ", and on request " + string.Join(", ", list.OnRequest) + (list.MergeOnRequest ? ", and any two merged" : ""));
        }

        private void Load()
        {
            try
            {
                if (File.Exists(_file))
                {
                    var saved = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(_file));
                    var answer = saved["answer"];
                    var address = saved["address"];
                    _list = LanguageList.Parse(answer);
                    // Without a list this is as if there was no file
                    _answer = _list == null ? null : answer;
                    _address = _list == null ? null : address;
                }
            }
            catch (Exception error)
            {
                _error("Couldn't read the saved languages of the subtitle service: " + error.Message);
            }
        }
    }

    /// <summary>Which subtitles every video should have.</summary>
    public class Wanted
    {
        /// <summary>The service makes these languages without being asked for them.</summary>
        public List<string> Normal;

        /// <summary>The same, with the merged pairs.</summary>
        public List<string> Always;

        /// <summary>These languages and pairs have to be asked for.</summary>
        public List<string> OnRequest;

        /// <summary>The language for people who haven't chosen one.</summary>
        public string Otherwise => Normal.FirstOrDefault();

        /// <summary>
        /// The languages that someone chose: the ticked ones without those that are locked, as they're
        /// always made. One that was chosen before it was locked stays, for when it isn't any more.
        /// </summary>
        public static List<string> Chosen(string ticked, string locked, string before)
        {
            var always = Missing.Languages(locked);
            return Missing.Languages(ticked).Except(always).Concat(Missing.Languages(before).Intersect(always)).ToList();
        }

        /// <summary>From the service's list, or from the settings if there isn't one.</summary>
        public static Wanted From(LanguageList list, string languages, bool merged, string onRequest, IEnumerable<PairRow> pairs)
        {
            var normal = list == null ? Missing.Languages(languages) : list.Always;
            var always = list != null ? list.Merged : merged ? new List<string> { Missing.Merged } : new List<string>();
            return new Wanted
            {
                Normal = normal,
                Always = normal.Concat(always).ToList(),
                // One that isn't offered now stays in the settings, for when it's back
                OnRequest = list == null ? new List<string>() : Missing.Languages(onRequest).Where(x => list.OnRequest.Contains(x))
                    .Concat(Pairs.Read(pairs).Where(x => !always.Contains(x) && x.Split('+').All(y => list.ForPairs.Contains(y))))
                    .ToList()
            };
        }
    }
}
