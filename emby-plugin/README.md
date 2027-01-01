# MultiSub for Emby

An Emby plugin that tells [MultiSub](../README.md) when a film or episode starts that
doesn't have all of the subtitles you want.

It only sends a message. MultiSub, which is the service in the settings here, does its own
check, makes the subtitles, and refreshes the item in Emby. Start that first.

If Emby and MultiSub have different paths for the same videos, then set `EMBY_PATH_MAP` in
MultiSub. See [Folders](../README.md#folders).

## Installing

1. Download `Emby.Plugins.MultiSub.dll` from the newest release that starts with `emby-v` on the
   [releases page](https://github.com/Rycochet/MultiSub/releases), and copy it to the `plugins` folder in Emby's data
   folder. The ones that start with `docker-v` are for the service.
2. Restart Emby.
3. Fill in the service address, and check the other settings, under **Plugins > MultiSub**.

## Settings

| Setting | What it does |
|---|---|
| Enable | |
| Service address | Like `http://multisub:8080`. The messages go to `/play` on it. Nothing is sent while this is empty. |
| Languages for every video | 🔒 is one that your service always makes. A ticked one is asked for whenever it is missing. See below. |
| Merged subtitles | A list of pairs, each with a top and a bottom language. 🔒 is one that your service always makes. See below. |
| Wanted languages | Only without a list from the service. English by default. |
| Also want merged English and Chinese | Only without a list from the service. Off by default. The subtitle with the title `en+zh`. |
| Tell people when their subtitles are ready | On by default. See below. |
| Ask for other languages when someone needs them | On by default. See below. |
| Libraries | Movie and TV libraries by default. After saving, only the ticked ones are used, so tick new libraries here too. |
| Update this plugin automatically | On by default. See below. |

The page is also in the menu on the left, for administrators.

Emby can't lock one tick or one row. So a 🔒 language that is unticked is ticked again after saving, and the 🔒 pairs have
their own table above the others.

## Updating

Once a day, a scheduled task in Emby called "Update MultiSub" looks at the releases of this repository. If there is a newer
version of the plugin, it's downloaded and replaces the plugin's file. Emby then says that it has to be restarted, and uses the
new version after that. **The plugin never restarts Emby itself.**

- Only finished releases that start with `emby-v` count, so no drafts or pre-releases.
- The file has to match the SHA-256 that GitHub gives for it, and has to be the same version as the release. It's only
  downloaded from GitHub's own addresses.
- If anything goes wrong, the old file stays, and the reason is in Emby's log.
- Nothing about you or your server is sent. GitHub does see your server's IP address, like with any download.

To turn it off, untick "Update this plugin automatically" in the settings. Then it doesn't contact GitHub at all, and updating works like
installing. To look for a new version straight away, run the task under **Scheduled Tasks**.

Emby's user needs to be able to write to the `plugins` folder.

## Translations

The settings page is in the language that Emby is shown in, or else the server's language, or else English. The message
that someone gets while watching is in the language of the subtitles, or else in English. The name MultiSub is never
translated.

There is one file for each language in `src/lang`: Arabic, Bengali, Chinese (Simplified and Traditional), English, French,
German, Hindi, Italian, Japanese, Korean, Marathi, Persian, Portuguese (Brazil), Russian, Spanish, Tamil, Telugu, Turkish,
Urdu and Vietnamese. They were translated by an AI, so corrections are welcome. The tests check that no text is missing.

## Which languages

The service can say which languages it makes, with `GET /languages`:

```json
{"always": ["en", "zh"], "merged": ["en+zh"], "on_request": ["fr", "de"], "merge_on_request": true}
```

- `always`, and the pairs in `merged`: every video should have these, and they have a 🔒 in the settings. The first one is the language for people who
  haven't chosen one.
- `on_request`: these can be ticked in the settings, and are then asked for whenever a video without them is started.
- `merge_on_request`: any two of all these languages can be asked for as one merged subtitle, and the settings have a list
  for them. The first language is on top, so `fr+en` and `en+fr` are two different subtitles.

It's read when Emby starts, every hour, and after saving the settings, or every 5 minutes while that doesn't work. The
last list is kept, also after a restart. If a service never gave one, then the wanted languages from the settings are used.

## What counts

- SDH subtitles count. Forced ones, and ones for only the signs, songs or commentary, don't.
- Subtitles made of pictures (PGS, DVD, DVB) don't count, as there is no text to translate.
- Chinese has to be Simplified. An embedded `chi` counts unless its title says Traditional.
- Regions are ignored for other languages, so Brazilian Portuguese is Portuguese.
- A merged subtitle (`Name.en-zh.en+zh.srt`) never counts as English, although Emby says it is. It only counts as that
  pair, in that order.
- With several versions of a film, only the one that is playing is checked.

## Telling people

Emby's player keeps the list of subtitles from when a video started. So someone gets a message when:

- subtitles in their language were missing when they pressed play, and have been added since
- they are still watching that video, in an app that can show messages
- their subtitle setting in Emby is "Always", or "Smart" and the sound isn't in their language. It's never shown
  for "None" or "Only forced", and any other setting works like "Smart".

Their language is their choice for subtitles in Emby, or else their choice for audio, or else the first of the
languages that every video should have. For "Smart", the choice for audio comes first when looking at the sound. If a video doesn't say
which language its sound is in, then only "Always" gives a message.

## Other languages

If someone's language (as above) isn't made for every video, it's asked for as well when they start a video
that doesn't have it, if their settings would show subtitles for that video. It's only for that video, and the
service decides if it can make it. The message to them then says that it's a rough translation.

## The message to the service

`POST /play`, with a timeout of 5 seconds:

```json
{"file": "/data/movies/Film (2000)/Film (2000).mkv", "event": "play", "source": "emby"}
```

With other languages there is also `"languages": ["de"]`, and with other pairs `"merged": ["fr+en"]`. The answer can have them in a list called `requested` or
`unsupported`. A service that doesn't know about this can ignore it.

A file isn't sent again for 10 minutes (or a language or pair for that file), unless the service couldn't be reached or had an
error. An answer of 400 means that it won't take the file, so that isn't tried again either.
Everything happens in the background, so playback never waits for it. Problems are only
in Emby's log, under `MultiSub`.

## Building

Needs the .NET 8 SDK:

```
dotnet build src -c Release
dotnet test tests
```

The version is 0.1.0, unless it's built with `-p:Version=1.2.3`. A release needs the version from its tag (`emby-v1.2.3`), as
the plugin won't update to a file with another one.
