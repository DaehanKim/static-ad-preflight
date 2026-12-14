# Static Ad Preflight

Check a ZIP or folder of display ads before you hand it off. Compare the files against a previous delivery, check a media plan saved as CSV, or do both at once.

A designer updates one headline and keeps the filename. A list of names still matches, but the bytes have changed. This is the output from comparing two 60-image test campaigns.

```console
$ ad-preflight revised.zip --baseline signed-off.zip --brief sizes.csv
59 unchanged  1 changed
CHANGED    launch-en_300x250.jpg
```

Everything runs locally. No account, ad platform token, network request during the check or server to deploy. ZIP members are read in memory.

## Quick start

Use a virtual environment and a current Python version. The only runtime dependency is Pillow. From a copy of this repository, run the following.

```sh
python -m pip install .
ad-preflight exports/
ad-preflight revised.zip --baseline signed-off.zip --require-match
ad-preflight exports/ --brief sample-brief.csv --json > preflight.json
```

With Pillow already installed, you can also run `python preflight.py exports/` from this folder. With uv, try `uv run --with Pillow preflight.py --help`.

## What gets checked

- Static JPG, JPEG and PNG files, including readability, actual format, dimensions and file size. The tool flags other file types.
- A size written in the filename such as `leader_728x90.png` must match the decoded image. An EXIF orientation that swaps the sides triggers a warning.
- The default profile uses 20 common [display ad dimensions](https://support.google.com/google-ads/answer/1722096?hl=en) and a conservative cap of 150,000 bytes. Use `--max-kb 200` to change the weight limit or `--any-size` to skip the default size list.
- A CSV brief replaces the size list with exact per-file rules. Missing and unexpected files are flagged. The optional fourth column overrides the weight limit for that file.
- A baseline adds a per-path SHA-256 comparison. A changed file may look identical after re-encoding or metadata edits. A rename appears as one missing and one added path.

### CSV brief

Keep the header as shown. Save as UTF-8. Use the exact relative path inside the delivery, including the extension. See [sample-brief.csv](sample-brief.csv).

```csv
Filename,Width,Height,Max KB
en/hero_300x250.jpg,300,250,150
fr/hero_300x250.jpg,300,250,150
```

Both inputs should start at the same folder level. Directory names are significant. Paths use forward slashes and NFC Unicode. Case-only collisions are rejected. Common Finder metadata and Thumbs.db are ignored.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | All current checks passed. Added or changed files are reported by default. |
| 1 | At least one file failed a check or is missing. With `--require-match`, added and changed files also cause this result. |
| 2 | Invalid input, ambiguous paths, unreadable archive or usage error. |

The JSON report includes every path, byte count, decoded pixel dimensions, status, issues and current and previous digests. A missing file has no current digest. Keep project names and reports private where needed.

### Limits

Use trusted working files. Per delivery the limits are 500 files, 8 MB each, 100 MB combined, 12 megapixels per image and 1,000 entries including directories. Use unencrypted stored or deflated ZIPs. Symlinks and animated assets are unsupported. The checker cannot decide whether a client approved a file or whether an ad platform will accept it.

## Other ways to review a set

- [Ad Set Check](https://kdhorizon64.gumroad.com/ad-set-check) is a free companion for visual comparison in a browser. Load the sample to inspect a changed headline without using a client file.
- For collecting decisions and delivering approved originals, [try the six-image review demo](https://kdhorizon64.gumroad.com/review-ad-demo). The separate [Banner Set Studio desktop app](https://kdhorizon64.gumroad.com/l/banner-set-studio?utm_source=github-preflight&utm_medium=documentation&utm_campaign=studio-trials) is a paid product from the same maker.

## Local tests

```sh
python -m unittest discover -s tests
```

The tests generate temporary images. They use no customer files or external services.
