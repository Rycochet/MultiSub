<img src="logo.svg" alt="" width="128" align="right">

# MultiSub

Makes the subtitles that your films and shows are missing, on your own server, in more than one language.

- **Transcribes** the sound when there is no subtitle in a language that is spoken
- **Translates** subtitles, to and from English
- **Merges** two languages into one subtitle, one above the other

It does this when a video is added or played, or when somebody asks for it. It can also work through the videos that you
have already. The subtitles are `.srt` files next to each video, so any player can use them.

> [!IMPORTANT]
> Everything is transcribed and translated by AI, so it can be wrong. Sometimes it makes up a line when nobody is speaking.

## What you need

| | |
|---|---|
| Docker | On Linux, 64-bit x86. The image is about 5.5 GB, as both of its models are inside. |
| Write access to your videos | The subtitles are written next to them. See [Folders](#folders). |
| [Ollama](https://ollama.com), with the model `hf.co/tencent/Hy-MT2-1.8B-GGUF:Q8_0` | Translates. About 2 GB. MultiSub can have Ollama download it, see [The translation model](#the-translation-model). |
| [subgen](https://github.com/McCloudS/subgen) | Turns speech into text. Without it, only videos that already have a subtitle get more of them. |
| An NVIDIA card | Optional, but much faster. 8 GB of memory is enough for everything together. |

The example [`compose.yaml`](compose.yaml) has all of it, apart from your media server.

## Starting

1. Download [`compose.yaml`](compose.yaml), and [`compose.nvidia.yaml`](compose.nvidia.yaml) if you have an NVIDIA card.
2. Change `/path/to/movies` and `/path/to/tv` to your folders, and `user:` to who owns them.
3. Start it:

   ```
   docker compose up -d
   ```

   or with an NVIDIA card, and its [Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html):

   ```
   docker compose -f compose.yaml -f compose.nvidia.yaml up -d
   ```

4. Open `http://your-server:8080`. It says so there if something is missing, like the translation model while that downloads.

> [!WARNING]
> There is no login. Anyone who can open the page can see what you have and ask for subtitles. Only use it inside your own
> network, or put something with a login in front of it.

## Telling it about new and played videos

| From | How |
|---|---|
| Emby | The [MultiSub plugin](#the-emby-plugin), or a webhook to `http://multisub:8080/emby` |
| Plex | A webhook to `http://multisub:8080/plex`, and `PLEX_URL` and `PLEX_TOKEN` |
| Jellyfin | The Webhook plugin to `http://multisub:8080/jellyfin`, and `JELLYFIN_URL` and `JELLYFIN_TOKEN`. Not tested yet. |
| Radarr and Sonarr | Set `RADARR_URL` and `RADARR_API_KEY`, or the same for Sonarr. New files are looked for every 5 minutes. |
| You | Search for the film or show on the page |
| Anything else | `POST /play`, see [For other programs](#for-other-programs) |

### The Emby plugin

Asks for what is missing when somebody presses play, and tells them in the player when their subtitles are ready. It also
asks for other languages when that person needs them, and keeps itself up to date.

It is in [`emby-plugin`](emby-plugin/README.md), with its own [releases](https://github.com/Rycochet/MultiSub/releases?q=emby).

## Folders

MultiSub needs to **write** to the folders with your films and shows. Put them at `/data/movies` and `/data/tv` in the
container, or say where they are with `MOVIES_FOLDERS` and `TV_FOLDERS`. Each film or show should have its own folder.

Your media server sends the path of a video as *it* sees it. If that is the same as in the container, then there is nothing
to do. If not, use `PATH_MAP`, with their folder first:

```yaml
PATH_MAP: "/mnt/films=/data/movies,/mnt/shows=/data/tv"
```

It works both ways, and for Windows paths like `\\nas\films=/data/movies`. If they don't all use the same paths, then each can
have its own: `PLEX_PATH_MAP`, `EMBY_PATH_MAP`, `JELLYFIN_PATH_MAP`, `RADARR_PATH_MAP` and `SONARR_PATH_MAP`. The log says so
when it's told about a video that it can't find.

## The translation model

MultiSub asks Ollama which models it has when it starts, and regularly after that. If the model isn't there:

- With `OLLAMA_PULL: "true"` it has Ollama download it, and shows how far it is on the page. Ollama needs the internet for that.
- Without it, or if the download fails, the page and the log say so, with the command to do it yourself:

  ```
  ollama pull hf.co/tencent/Hy-MT2-1.8B-GGUF:Q8_0
  ```

Nothing is lost while it isn't there. Translations wait, and everything else goes on.

English to Chinese also has a small, fast model inside the image. It does the videos that you had already, and new ones if
Ollama can't. The better model in Ollama does all the rest.

## Settings

These are environment variables. Every one can also be read from a file, by adding `_FILE` to its name, which is how
[Docker secrets](https://docs.docker.com/compose/how-tos/use-secrets/) work:

```yaml
services:
  multisub:
    environment:
      EMBY_URL: "http://emby:8096"
      EMBY_TOKEN_FILE: "/run/secrets/emby_token"
    secrets:
      - emby_token

secrets:
  emby_token:
    file: ./secrets/emby_token.txt
```

`EMBY_TOKEN: "abc..."` works too, but then anybody who can look at the container can read it. Using both is an error. One with an
address but no key isn't used, and the page says so.

| Setting | Default | |
|---|---|---|
| `LANGUAGES_ALWAYS` | `en,zh` | Made for every new or played video. English always is, as the others are translated from it. |
| `LANGUAGES_ON_REQUEST` | | Only made for a video when somebody asks |
| `MERGED_ALWAYS` | `en+zh` | Pairs to merge for every video, with commas between them. The first language goes on top. |
| `BACKLOG` | `false` | Also work through the videos that you have already, after the new ones. Looks for them once a month. |
| `BACKLOG_TRANSCRIBE` | `false` | With `BACKLOG`, also transcribe the ones without any subtitle. This can take weeks. |
| `TIDY_NAMES` | `false` | May rename subtitles that it didn't make: `.chi.srt` to `.zh.srt`, and a `.zh.srt` with English in it too to a merged one |
| `THREADS` | `2` | Processor threads for each part that is working |
| `USE_GPU` | `true` | `false` never uses the card for its own models. Without a card it uses the processor by itself. |
| `OLLAMA_URL` | | Like `http://ollama:11434` |
| `OLLAMA_PULL` | `false` | May have Ollama download the model |
| `OLLAMA_MODEL` | `hf.co/tencent/Hy-MT2-1.8B-GGUF:Q8_0` | Another size of the same model, like `Q4_K_M`. Others need a different prompt. |
| `SUBGEN_URL` | | Like `http://subgen:9000` |
| `PLEX_URL`, `PLEX_TOKEN` | | Also refreshes the video in Plex when it has a new subtitle |
| `PLEX_VERIFY` | `true` | `false` for an `https://` address that Plex's certificate isn't for. Only inside your own network. |
| `EMBY_URL`, `EMBY_TOKEN` | | Also refreshes the video in Emby |
| `JELLYFIN_URL`, `JELLYFIN_TOKEN` | | Also refreshes the video in Jellyfin |
| `RADARR_URL`, `RADARR_API_KEY` | | |
| `SONARR_URL`, `SONARR_API_KEY` | | |
| `MOVIES_FOLDERS`, `TV_FOLDERS` | `/data/movies`, `/data/tv` | In the container, with commas between them |
| `PATH_MAP` | | See [Folders](#folders) |
| `FAST_PAUSE`, `MERGE_PAUSE` | `0`, `2` | Seconds to wait after each translation or merge of a video that you had already, to leave more for others |

Keep `/app/data`, as the queue and the record of every file it made are in there. `/app/cache` only saves some time.

### Languages

Translates to and from Arabic, Bengali, Burmese, Cantonese, Chinese, Czech, Dutch, Filipino, French, German, Gujarati, Hebrew,
Hindi, Indonesian, Italian, Japanese, Kazakh, Khmer, Korean, Malay, Marathi, Mongolian, Persian, Polish, Portuguese, Russian,
Spanish, Tamil, Telugu, Thai, Tibetan, Turkish, Ukrainian, Urdu, Uyghur and Vietnamese. Use their two letter codes. Chinese is
Simplified.

### Names

| File | |
|---|---|
| `Film (2000).en.srt` | English |
| `Film (2000).zh.srt`, `Film (2000).zh-hans.srt` | Chinese from the sound, and translated |
| `Film (2000).en-zh.en+zh.srt` | English above Chinese. Players show it as English, with `en+zh` as its title. |

It never overwrites a subtitle, and leaves alone what it didn't make unless `TIDY_NAMES` is on.

## For other programs

| | |
|---|---|
| `GET /languages` | What can be made |
| `POST /play` | `{"file": "...", "languages": ["fr"], "merged": ["fr+en"]}`. The last two are optional. |
| `GET /status` | Numbers, for a dashboard like [Homepage](https://gethomepage.dev) |
| `GET /health` | 200 while it's well |

```
curl http://multisub:8080/play -H "Content-Type: application/json" -d '{"file": "/data/movies/Film (2000)/Film (2000).mkv"}'
```

### Homepage

A tile with the logo and the numbers from `/status`, as labels for the container. The same settings work in Homepage's own
`services.yaml`.

```yaml
labels:
  homepage.group: "Media"
  homepage.name: "MultiSub"
  homepage.icon: "https://raw.githubusercontent.com/Rycochet/MultiSub/master/logo.png"
  homepage.href: "http://your-server:8080"
  homepage.description: "Missing and merged subtitles"
  homepage.widget.type: "customapi"
  homepage.widget.url: "http://multisub:8080/status"
  homepage.widget.refreshInterval: "60000"
  homepage.widget.mappings[0].label: "New"
  homepage.widget.mappings[0].field: "new"
  homepage.widget.mappings[0].format: "number"
  homepage.widget.mappings[1].label: "Library"
  homepage.widget.mappings[1].field: "library"
  homepage.widget.mappings[1].format: "number"
  homepage.widget.mappings[2].label: "Today"
  homepage.widget.mappings[2].field: "today"
  homepage.widget.mappings[2].format: "number"
  homepage.widget.mappings[3].label: "Days left"
  homepage.widget.mappings[3].field: "days_left"
  homepage.widget.mappings[3].format: "number"
```

## Building

```
docker build -t multisub .
```

The tests, which need Python 3.13 and ffmpeg:

```
cd app/tests && python -m unittest
```

Changes go through a pull request. Its title decides the version of the next release: `fix: ...` raises the last number,
`feat: ...` the middle one, and `feat!: ...` is for changes that break something. The image and the plugin are released
apart, each only when its own code has changed.

## Licence

[GPL-3.0](LICENSE). The image also has work by others in it, see [`matcher/licences`](matcher/licences/README.md).
