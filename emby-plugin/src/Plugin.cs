using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Emby.Web.GenericEdit.Common;
using Emby.Web.GenericEdit.Elements;
using Emby.Web.GenericEdit.Elements.DxGrid;
using MediaBrowser.Common;
using MediaBrowser.Common.Plugins;
using MediaBrowser.Controller.Library;
using MediaBrowser.Controller.Plugins;
using MediaBrowser.Model.Drawing;
using MediaBrowser.Model.Entities;
using MediaBrowser.Model.Plugins;

namespace Emby.Plugins.MultiSub
{
    public class Plugin : BasePluginSimpleUI<PluginOptions>, IHasThumbImage
    {
        private readonly IApplicationHost _host;

        public Plugin(IApplicationHost applicationHost) : base(applicationHost)
        {
            _host = applicationHost;
            Instance = this;
        }

        public static Plugin Instance { get; private set; }

        public PluginOptions Options => GetOptions();

        /// <summary>What the service can make. Null until Emby has started.</summary>
        public ServiceLanguages Service { get; set; }

        public Wanted Wanted(PluginOptions options)
        {
            return MultiSub.Wanted.From(Service?.For(options.ServiceUrl), options.Languages, options.Merged,
                options.OnRequest, options.Pairs);
        }

        public const string Title = "MultiSub";

        public override string Name => Title;

        public override string Description => "Asks your subtitle service for missing subtitles when a film or episode starts";

        public override Guid Id { get; } = new Guid("b0a4c7f2-51d9-4e0b-8c36-7d1e92f5a684");

        // Emby shows it as 16:9, and cuts off the rest of any other shape
        public ImageFormat ThumbImageFormat => ImageFormat.Png;

        public Stream GetThumbImage()
        {
            return GetType().Assembly.GetManifestResourceStream("Emby.Plugins.MultiSub.thumb.png");
        }

        /// <summary>The IDs of the libraries to check.</summary>
        public List<string> Libraries(PluginOptions options)
        {
            return Missing.Libraries(options.Libraries,
                Folders().Select(x => new KeyValuePair<string, string>(x.ItemId, x.CollectionType)));
        }

        private List<VirtualFolderInfo> Folders() => _host.Resolve<ILibraryManager>().GetVirtualFolders();

        protected override PluginOptions OnBeforeShowUI(PluginOptions options)
        {
            // A copy, so opening the page doesn't change what is used until it's saved
            var shown = options.Copy();
            shown.Libraries = string.Join(",", Libraries(options));
            shown.LibraryList = Folders()
                .Where(x => x.CollectionType == "movies" || x.CollectionType == "tvshows"
                    || x.CollectionType == "mixed" || string.IsNullOrEmpty(x.CollectionType))
                .Select(x => new EditorSelectOption { Value = x.ItemId, Name = x.Name, IsEnabled = true })
                .ToList();
            ShowLanguages(shown, Service?.For(options.ServiceUrl));
            return base.OnBeforeShowUI(shown);
        }

        // The page shows the same object after saving, so this is needed then as well
        private static void ShowLanguages(PluginOptions shown, LanguageList list)
        {
            shown.HasList = list != null;
            var languages = Missing.Languages(shown.Languages);
            shown.Languages = string.Join(",", languages);
            shown.LanguageList = Notice.Known.Concat(languages.Except(Notice.Known)).Select(x => Choice(x)).ToList();

            var always = list?.Always ?? new List<string>();
            var offered = list?.OnRequest ?? new List<string>();
            var chosen = Missing.Languages(shown.OnRequest).Except(always).ToList();
            shown.Locked = string.Join(",", always);
            shown.Ticked = string.Join(",", always.Concat(chosen));
            shown.TickedList = always.Select(x => new EditorSelectOption { Value = x, Name = Texts.Lock + Texts.Name(x), IsEnabled = false })
                .Concat(offered.Select(x => Choice(x)))
                .Concat(chosen.Except(offered).Select(x => Choice(x, false))).ToList();

            var lockedPairs = list?.Merged ?? new List<string>();
            var pairs = Pairs.Read(shown.Pairs).Except(lockedPairs).ToList();
            shown.HasPairs = list != null && list.MergeOnRequest;
            shown.HasLockedPairs = shown.HasPairs && lockedPairs.Count > 0;
            shown.AboutPairs = new LabelItem(Texts.Get("pairsHelp"));
            shown.LockedPairs = lockedPairs.Select(x => x.Split('+'))
                .Select(x => new PairRow { Top = Texts.Lock + Texts.Name(x[0]), Bottom = Texts.Lock + Texts.Name(x[1]) }).ToList();
            shown.LockedTable = Table(null, true);
            shown.Pairs = Pairs.Rows(pairs);
            var forPairs = list?.ForPairs.ToList() ?? new List<string>();
            shown.PairTable = Table(forPairs.Select(x => Choice(x))
                .Concat(pairs.SelectMany(x => x.Split('+')).Distinct().Except(forPairs).Select(x => Choice(x, false)))
                .ToArray(), !shown.HasLockedPairs);
        }

        // Without choices it can't be changed
        private static DxDataGrid Table(EditorSelectOption[] choices, bool names)
        {
            DxGridColumn Column(string field, string caption, int? width) => new DxGridColumn
            {
                dataField = field,
                caption = caption,
                allowSorting = false,
                allowEditing = choices != null,
                // The empty row would look like there is nothing there
                showEditorAlways = choices != null,
                editorOptions = new Dictionary<string, string> { ["placeholder"] = Texts.Get("choose") },
                width = width,
                minWidth = 260,
                lookup = choices == null ? null : new DxGridLookup
                {
                    dataSource = choices,
                    valueExpr = nameof(EditorSelectOption.Value),
                    displayExpr = nameof(EditorSelectOption.Name),
                    allowClearing = true
                }
            };
            return new DxDataGrid(new DxGridOptions
            {
                showColumnHeaders = names,
                // The same width in both tables, so they look like one
                columns = new DxGridColumnList
                {
                    Column(nameof(PairRow.Top), Texts.Get("top"), 320), Column(nameof(PairRow.Bottom), Texts.Get("bottom"), null)
                },
                editing = new DxGridEditing { allowUpdating = choices != null, mode = DxGridEditing.GridEditMode.cell }
            });
        }

        private static EditorSelectOption Choice(string language, bool available = true)
        {
            var name = Texts.Name(language);
            return new EditorSelectOption
            {
                Value = language,
                Name = available ? name : Texts.Get("notAvailable", name),
                IsEnabled = true
            };
        }

        protected override void OnCreatePageInfo(PluginPageInfo page)
        {
            base.OnCreatePageInfo(page);
            page.EnableInMainMenu = true;
            page.DisplayName = Name;
            page.MenuIcon = "closed_caption";
        }

        protected override void OnOptionsSaved(PluginOptions options)
        {
            base.OnOptionsSaved(options);
            // The address may have changed
            var service = Service;
            if (service != null && options.Enabled)
            {
                Task.Run(() => service.Refresh(options.ServiceUrl));
            }
        }

        protected override bool OnOptionsSaving(PluginOptions options)
        {
            options.Libraries = options.Libraries ?? "";
            options.Languages = options.Languages ?? "";
            if (options.HasList)
            {
                options.OnRequest = string.Join(",", MultiSub.Wanted.Chosen(options.Ticked, options.Locked, options.OnRequest));
            }
            // The address may be a different one now
            ShowLanguages(options, Service?.For(options.ServiceUrl));
            return base.OnOptionsSaving(options);
        }
    }
}
