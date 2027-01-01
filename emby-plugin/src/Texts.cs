using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace Emby.Plugins.MultiSub
{
    /// <summary>
    /// The texts from the files in lang. The settings page is in the language that Emby shows it in,
    /// or else the server's, or else English. Nothing here needs Emby.
    /// </summary>
    public static class Texts
    {
        public const string Lock = "\U0001F512 ";

        private const string Folder = "Emby.Plugins.MultiSub.lang.";

        private static readonly ConcurrentDictionary<string, Dictionary<string, string>> Files =
            new ConcurrentDictionary<string, Dictionary<string, string>>();

        /// <summary>The languages that there is a file for.</summary>
        public static readonly List<string> Languages = typeof(Texts).Assembly.GetManifestResourceNames()
            .Where(x => x.StartsWith(Folder, StringComparison.Ordinal))
            .Select(x => x.Substring(Folder.Length, x.Length - Folder.Length - ".json".Length)).ToList();

        /// <summary>Gives the language in the server's settings.</summary>
        public static Func<string> Server { get; set; } = () => null;

        /// <summary>The language for the page that is being made now.</summary>
        public static string Current => Find(CultureInfo.CurrentUICulture.Name) ?? Find(Server()) ?? "en";

        /// <summary>The file for a language like "pt-BR", or null if there is none.</summary>
        public static string Find(string culture)
        {
            var parts = (culture ?? "").Replace('_', '-').Split('-');
            var language = parts[0].ToLowerInvariant();
            if (language == "zh")
            {
                var traditional = parts.Skip(1).Select(x => x.ToUpperInvariant()).ToList();
                language = traditional.Contains("HANS") ? "zh-Hans"
                    : traditional.Any(x => x == "HANT" || x == "TW" || x == "HK" || x == "MO") ? "zh-Hant" : "zh-Hans";
            }
            return Languages.Contains(language) ? language : null;
        }

        public static string Get(string key, params object[] values) => In(Current, key, values);

        public static string In(string language, string key, params object[] values)
        {
            var text = File(language).TryGetValue(key, out var found) ? found : File("en")[key];
            return values.Length > 0 ? string.Format(CultureInfo.InvariantCulture, text, values) : text;
        }

        public static Dictionary<string, string> File(string language)
        {
            return Files.GetOrAdd(language, x =>
            {
                using (var stream = typeof(Texts).Assembly.GetManifestResourceStream(Folder + x + ".json"))
                using (var reader = new StreamReader(stream))
                {
                    return JsonSerializer.Deserialize<Dictionary<string, string>>(reader.ReadToEnd());
                }
            });
        }

        /// <summary>The name of a language, or both of a merged pair, in the language of the page.</summary>
        public static string Name(string language) => Name(language, Current);

        /// <summary>The name of a language, or both of a merged pair, in another language.</summary>
        public static string Name(string language, string shownIn)
        {
            if (language.Contains("+"))
            {
                return string.Join(" + ", language.Split('+').Select(x => Name(x, shownIn)));
            }
            var before = CultureInfo.CurrentUICulture;
            try
            {
                var page = new CultureInfo(shownIn);
                CultureInfo.CurrentUICulture = page;
                var name = new CultureInfo(language).DisplayName;
                // Without the system's language data, or for a code that it doesn't know
                return shownIn == "en" || name.Length == 0 || name == language || name.StartsWith("Unknown", StringComparison.Ordinal)
                    ? Notice.Name(language) : char.ToUpper(name[0], page) + name.Substring(1);
            }
            catch (CultureNotFoundException)
            {
                return Notice.Name(language);
            }
            finally
            {
                CultureInfo.CurrentUICulture = before;
            }
        }
    }

    /// <summary>The name of a setting, by its key in the files.</summary>
    [AttributeUsage(AttributeTargets.Property)]
    public sealed class NameAttribute : DisplayNameAttribute
    {
        public NameAttribute(string key) : base(key) { }

        public override string DisplayName => Texts.Get(DisplayNameValue);
    }

    /// <summary>The explanation of a setting, by its key in the files.</summary>
    [AttributeUsage(AttributeTargets.Property)]
    public sealed class HelpAttribute : DescriptionAttribute
    {
        public HelpAttribute(string key) : base(key) { }

        public override string Description => Texts.Get(DescriptionValue);
    }

    /// <summary>
    /// .NET remembers the explanation of a setting after the first time, so it would stay in the
    /// language that the page was first opened in. This reads it again each time.
    /// </summary>
    public sealed class FreshTexts : TypeDescriptionProvider
    {
        public FreshTexts() : base(TypeDescriptor.GetProvider(typeof(object))) { }

        public override ICustomTypeDescriptor GetTypeDescriptor(Type objectType, object instance)
        {
            return new Properties(base.GetTypeDescriptor(objectType, instance));
        }

        private sealed class Properties : CustomTypeDescriptor
        {
            public Properties(ICustomTypeDescriptor parent) : base(parent) { }

            public override PropertyDescriptorCollection GetProperties() => Fresh(base.GetProperties());

            public override PropertyDescriptorCollection GetProperties(Attribute[] attributes) => Fresh(base.GetProperties(attributes));

            private static PropertyDescriptorCollection Fresh(PropertyDescriptorCollection properties)
            {
                return new PropertyDescriptorCollection(properties.Cast<PropertyDescriptor>()
                    .Select(x => (PropertyDescriptor)new Property(x)).ToArray());
            }
        }

        private sealed class Property : PropertyDescriptor
        {
            private readonly PropertyDescriptor _property;

            public Property(PropertyDescriptor property) : base(property)
            {
                _property = property;
            }

            public override string Description => ((DescriptionAttribute)Attributes[typeof(DescriptionAttribute)]).Description;

            public override Type ComponentType => _property.ComponentType;

            public override bool IsReadOnly => _property.IsReadOnly;

            public override Type PropertyType => _property.PropertyType;

            public override TypeConverter Converter => _property.Converter;

            public override bool CanResetValue(object component) => _property.CanResetValue(component);

            public override object GetValue(object component) => _property.GetValue(component);

            public override void ResetValue(object component) => _property.ResetValue(component);

            public override void SetValue(object component, object value) => _property.SetValue(component, value);

            public override bool ShouldSerializeValue(object component) => _property.ShouldSerializeValue(component);
        }
    }
}
