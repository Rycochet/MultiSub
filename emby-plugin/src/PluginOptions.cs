using System.Collections.Generic;
using System.ComponentModel;
using Emby.Web.GenericEdit;
using Emby.Web.GenericEdit.Common;
using Emby.Web.GenericEdit.Elements;
using Emby.Web.GenericEdit.Validation;
using MediaBrowser.Model.Attributes;

namespace Emby.Plugins.MultiSub
{
    // The texts are in the files in lang
    public class PluginOptions : EditableOptionsBase
    {
        static PluginOptions()
        {
            // As an attribute it isn't found, because of how Emby loads plugins
            TypeDescriptor.AddProvider(new FreshTexts(), typeof(PluginOptions));
        }

        public override string EditorTitle => Plugin.Title;

        public override string EditorDescription => Texts.Get("about");

        // Emby puts the first setting right under the text above
        public SpacerItem Space { get; set; } = new SpacerItem(SpacerSize.Small);

        [Name("enable")]
        public bool Enabled { get; set; } = true;

        [Name("address")]
        [Help("addressHelp")]
        public string ServiceUrl { get; set; } = "";

        /// <summary>Whether the service has said what it can make. Filled in when the page is opened.</summary>
        [Browsable(false)]
        public bool HasList { get; set; }

        /// <summary>The languages that are ticked on the page, with the ones that are always made.</summary>
        [Name("languages")]
        [Help("languagesHelp")]
        [VisibleCondition(nameof(HasList), SimpleCondition.IsTrue)]
        [EditMultilSelect]
        [SelectItemsSource(nameof(TickedList))]
        public string Ticked { get; set; } = "";

        [Browsable(false)]
        public List<EditorSelectOption> TickedList { get; set; } = new List<EditorSelectOption>();

        /// <summary>The ones on the page that are always made, and so aren't a choice.</summary>
        [Browsable(false)]
        public string Locked { get; set; } = "";

        /// <summary>The languages that someone chose to ask for.</summary>
        [Browsable(false)]
        public string OnRequest { get; set; } = "";

        /// <summary>Whether the service can make any merged pair. Filled in when the page is opened.</summary>
        [Browsable(false)]
        public bool HasPairs { get; set; }

        [Browsable(false)]
        public bool HasLockedPairs { get; set; }

        // Emby doesn't show the name or description of a table
        [VisibleCondition(nameof(HasPairs), SimpleCondition.IsTrue)]
        public LabelItem AboutPairs { get; set; } = new LabelItem("");

        // Emby can't lock one row, so the pairs that are always made have their own table above the other
        [VisibleCondition(nameof(HasLockedPairs), SimpleCondition.IsTrue)]
        [GridDataSource(nameof(LockedPairs))]
        public DxDataGrid LockedTable { get; set; }

        [Browsable(false)]
        public List<PairRow> LockedPairs { get; set; } = new List<PairRow>();

        [Name("pairs")]
        [VisibleCondition(nameof(HasPairs), SimpleCondition.IsTrue)]
        [GridDataSource(nameof(Pairs))]
        public DxDataGrid PairTable { get; set; }

        [Browsable(false)]
        public List<PairRow> Pairs { get; set; } = new List<PairRow>();

        // Only used without a list from the service
        [Name("wanted")]
        [Help("wantedHelp")]
        [VisibleCondition(nameof(HasList), SimpleCondition.IsFalse)]
        [EditMultilSelect]
        [SelectItemsSource(nameof(LanguageList))]
        public string Languages { get; set; } = "en";

        [Browsable(false)]
        public List<EditorSelectOption> LanguageList { get; set; } = new List<EditorSelectOption>();

        [Name("merged")]
        [Help("mergedHelp")]
        [VisibleCondition(nameof(HasList), SimpleCondition.IsFalse)]
        public bool Merged { get; set; }

        [Name("notify")]
        [Help("notifyHelp")]
        public bool Notify { get; set; } = true;

        [Name("others")]
        [Help("othersHelp")]
        public bool AskForOthers { get; set; } = true;

        [Name("libraries")]
        [Help("librariesHelp")]
        // Null until it's saved, as that means the movie and TV libraries
        [EditMultilSelect]
        [SelectItemsSource(nameof(LibraryList))]
        public string Libraries { get; set; }

        /// <summary>The choices for the setting above, which are filled in when the page is opened.</summary>
        [Browsable(false)]
        public List<EditorSelectOption> LibraryList { get; set; } = new List<EditorSelectOption>();

        [Name("update")]
        [Help("updateHelp")]
        public bool AutoUpdate { get; set; } = true;

        protected override void Validate(ValidationContext context)
        {
            base.Validate(context);
            var problem = MultiSub.Pairs.Problem(Pairs, Plugin.Instance?.Service?.For(ServiceUrl)?.Merged);
            if (problem != null)
            {
                context.AddValidationError(nameof(PairTable), problem);
            }
        }

        public PluginOptions Copy() => (PluginOptions)MemberwiseClone();
    }
}
