# PixHound

[日本語](README.md) | **English**

**A macOS app for finding images on DuckDuckGo and reviewing, saving, and organizing them one at a time.**

Search by a person’s name or general keywords, inspect each original image, and choose **Save** or **Skip**. PixHound checks for duplicates among your saved images and lets you compare similar images side by side.

[**Download the DMG for Apple silicon**](https://github.com/sakamotty/PixHound/releases/latest/download/PixHound-arm64.dmg) · [Releases](https://github.com/sakamotty/PixHound/releases) · [Usage](#usage) · [❤️ Support development](https://github.com/sponsors/sakamotty)

<img src="docs/screenshots/en/review.png" alt="PixHound showing an original image with Save and Skip controls" width="960">

*The screenshots show the app’s English interface using sample artwork created for documentation.*

## Features

- **Search for people or general keywords** — Person mode matches the name in the source page’s information and checks for the presence of faces and bodies. Keyword mode also supports scenery, animals, products, and more.
- **Save the original data** — Review images before saving, set minimum dimensions, and keep existing files without overwriting them.
- **Check for duplicates** — Identical images are left out automatically. Similar images appear on a comparison screen for you to decide.
- **Remember saved and skipped images** — When you search again using the same save location, previously saved or skipped image URLs are left out so you can find new candidates.
- **Explore source pages** — Look for images within a page and on subsequent pages of the same gallery or article.

The interface uses Japanese or English according to your macOS language settings.

## Requirements

| Requirement | Supported configuration |
|---|---|
| Mac | Apple silicon (M-series) |
| macOS | 14 Sonoma or later |
| Browser | Bundled with the app; no separate installation required |
| Internet connection | Used for searching, checking source pages, and downloading images |

The browser runtime (Electron / Chromium), Python, Pillow, and Playwright are bundled with the app. You do not need to install them separately. An Intel build will not be distributed until it has been tested on an Intel Mac.

## Download and installation

1. Download **`PixHound-arm64.dmg`** from the [latest release](https://github.com/sakamotty/PixHound/releases/latest).
2. Open the DMG and **drag `PixHound.app` to the adjacent Applications folder**.
3. When copying finishes, eject the DMG and open PixHound from Applications.

Each release also includes `SHA256SUMS.txt`.

### If macOS blocks the first launch

PixHound is distributed with an ad hoc signature and is not notarized by Apple. If macOS prevents it from opening:

1. Dismiss the warning.
2. Open **System Settings → Privacy & Security**.
3. Click **Open Anyway** next to the warning about PixHound, then choose **Open** in the confirmation dialog.
4. If macOS asks for a password, enter your Mac login password.

Subsequent launches work normally.

## Usage

### 1. Choose a search mode and enter a search term

Select **Person** to search for someone by name, or **Keyword** to search for scenery, animals, products, and other subjects. Enter a search term and click **Find Images**.

DuckDuckGo is the search source. Searching and reading source pages use the bundled browser. No window is created until verification is needed or you open Source. Your everyday browser, settings, and credentials are not used. The search field is cleared when you reopen the app, but you can select recent searches using the clock button beside it.

<details>
<summary>View the search screen</summary>

<img src="docs/screenshots/en/search.png" alt="The search screen with Keyword mode selected and Sample images entered" width="960">

</details>

### 2. Confirm where to save this search

**Save Location for This Search** always appears before a search starts. Check or change the folder, then click **Start Search**. Choosing **Cancel** leaves the search unstarted.

The initial location is `~/Pictures/search term`. You can change the parent folder in **Search Settings**. A location chosen for one search does not become the next search’s default.

<img src="docs/screenshots/en/destination.png" alt="The dialog for checking or changing the save location before a search starts" width="640">

### 3. Review each original image and choose Save or Skip

Images that meet your settings appear one at a time. **Save** saves the original data; **Skip** moves to the next candidate. Click **Source** to check the page where the image was found.

| Action while reviewing an image | Key | Effect |
|---|---|---|
| Save | `y` | Save the displayed image |
| Skip | `Enter` / `n` | Remember this image URL for the save location and omit it from later searches |
| Stop | `Esc` | Stop the search and wait for the dedicated browser to close and the run record to be saved |
| Undo Decision | `⌘Z` | Revisit the most recent Save or Skip decision while the search is running |

**On the image review screen, `Enter` means Skip.** Undoing a save moves that file to the Trash so you can choose again. Undo is unavailable after the search ends.

### 4. Compare similar images

Use **Compare Duplicates** to view a candidate alongside existing images. Tabs such as **Original** and **EXISTING 1** also let you inspect individual images at a larger size.

<img src="docs/screenshots/en/comparison.png" alt="The comparison screen showing NEW and EXISTING images with their dimensions" width="960">

If the candidate is at least as large as an existing image in both width and height, you can select **After saving, move same-size or smaller existing images (…) to the Trash**. This option is off by default. Existing images are moved to the Trash only after the new image has been saved successfully.

## Where are saved images?

Images go into a dated subfolder inside the location you confirmed before searching.

```text
Pictures/
└── Sample images/             ← Location for this search
    └── collected_YYYY-MM-DD/   ← Saved original images
```

Click **Open Save Location** to open the folder in Finder. By default, newly saved images open in Preview when the search finishes.

## Common settings

Open **Search Settings** at the lower left. Settings are retained across app launches.

| Setting | Default and usage |
|---|---|
| Minimum width and height | At least 500 px on each side |
| Maximum images to save | `-1` means no limit. Use a value such as `1` to try saving just one image |
| Candidates per search engine | 50. Results omitted because their URLs were already saved or skipped do not count toward this limit |
| Extra images per page | 30 |
| Directly linked related pages | 1 |
| Pages per related gallery | 1. Use `-1` to follow a related gallery through its remaining pages |
| SafeSearch | Moderate |
| Parent folder for saving | `~/Pictures` |
| Recent searches | Enabled, up to 30 terms. You can disable, clear, or change the history limit |

<details>
<summary>View the settings screen</summary>

<img src="docs/screenshots/en/settings.png" alt="Search Settings with image dimensions, limits, page discovery, and save location options" width="650">

</details>

To remove only the records of images you skipped, use **Clear Skip History** in settings. Saved images and their saved-image records are retained.

## Troubleshooting

### The embedded browser is missing

Reinstall the app. You do not need to install Chrome or another browser separately.

### Verification or an access check appears

Complete the check manually in the dedicated browser window. Once image search results are visible, click **Continue After Verifying** in PixHound. If you cannot complete the check, choose **Stop**. The app does not solve verification challenges automatically or bypass access restrictions.

### An image takes a long time to download

The app shows whether it is checking a source page, downloading an image, or retrying. Repeated timeouts from the same image host cause its remaining candidates to be omitted for that search. See [download behavior (Japanese)](docs/BEHAVIOR.md#応答しない画像配信先).

### Does the app identify someone from their face?

Person mode matches the name in the source page’s information and checks whether faces or bodies are present in the image. It does not identify people by their faces or compare them with saved portraits to verify identity.

### Search behavior has changed

PixHound operates the search interface rather than using an official search API. Changes to DuckDuckGo or source websites, and their access restrictions, can affect how it works.

## Data, detailed behavior, and development

Search history and run records are stored on this Mac and are not sent to the developer. Search terms are sent to DuckDuckGo, and image and page requests are sent to the corresponding websites. Check each source website for the image’s usage terms. Use this app at your own risk.

The following detailed documents are currently in Japanese:

- [Stored information and how to delete it](docs/PRIVACY.md)
- [Detailed search, saving, and comparison behavior](docs/BEHAVIOR.md)
- [Building from source, testing, and internal structure](docs/DEVELOPMENT.md)
- [DMG release procedure](RELEASING.md)
- [Derivation from and coexistence with PixHoundPrivate](FORK.md)

## License

[MIT License](LICENSE). The bundled search engine is published under the same license. Full license texts for Electron, Chromium, CPython, Pillow, Playwright, greenlet, and the software they include are available through **Search Settings → Show Licenses** and inside the DMG.
