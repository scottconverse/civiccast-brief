# CivicCast Brief

CivicCast Brief turns public meetings into reporting residents can check: cited stories, recaps and two-host audio episodes, with recording timestamps and official document links. A local editor desk controls review, publication and a weekly newsletter under the publisher's own masthead.

**Version 1.1.0** adds native Mac and Ubuntu operator packages, an editor-curated newsletter, optional labeled sponsorship and clearer weekly outcomes. The publisher owns the masthead, mailing list and revenue; CivicCast Brief takes no platform cut.

[Download 1.1.0](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.1.0) · [User manual](docs/user-manual.md) · [First newsletter](docs/publisher-newsletter.md) · [Project website](https://scottconverse.github.io/civiccast-brief/) · [Example city sites](https://civiccastbrief.org/)

## Install and open your desk

Choose the package for your computer from the release, and check its published SHA-256 before installation.

| Computer | Package | Open after installation |
|---|---|---|
| Windows 11, x64 | [CivicCastBrief-Setup-1.1.0.exe](https://github.com/scottconverse/civiccast-brief/releases/download/v1.1.0/CivicCastBrief-Setup-1.1.0.exe) | **CivicCast Brief desk** in the Start menu |
| macOS 15 Sequoia, Apple Silicon arm64 | [CivicCast-Brief-1.1.0-arm64.pkg](https://github.com/scottconverse/civiccast-brief/releases/download/v1.1.0/CivicCast-Brief-1.1.0-arm64.pkg) | **CivicCast Brief** in Applications |
| Ubuntu 24.04 LTS, x86_64 | [civiccast-brief_1.1.0_amd64.deb](https://github.com/scottconverse/civiccast-brief/releases/download/v1.1.0/civiccast-brief_1.1.0_amd64.deb) | **CivicCast Brief** in Applications, or `civiccast-brief desk` |

Windows Setup installs for the current user. Mac Installer and Ubuntu apt require administrator approval for application installation. Your desk opens at `http://127.0.0.1:8765/`; the application listens on this computer's loopback address. Native packages include Python and the application dependencies. Mac includes its media tools; Ubuntu installs its operating-system dependencies through apt.

See [Mac instructions](docs/macos-operator.md), [Ubuntu instructions](docs/ubuntu-operator.md) and the [full installation guide](docs/user-manual.md#install-the-program). Intel Macs, ARM Linux and Ubuntu 22.04 are outside the verified native targets.

## Your first meeting and edition

1. Create a local desk account. Open **This computer** and configure the writing providers you actually have. Installing the application does not install a capable writing model or provide a provider account.
2. Add a city through **Sources → Find a city's sources**. Confirm the governing body, official source and meeting date. Check the discovered sources.
3. Run **Test one meeting**. Its drafts stay in review. Open each article and episode, inspect **Problems**, and follow the citations to the recording or document page. Check important decisions against the official agenda and record before approval.
4. Publish the items you intend to use and export/build your city site. Set **Website** to the actual reader URL. The newsletter selects these published inputs; a desk approval alone is not a public website deployment.
5. Open **Newsletter**. Enter your masthead, subject and editor introduction, choose published local items, and put the lead at position **1**. Save and open the mobile-friendly preview.
6. Keep funding disabled for an editorial-only edition, or explicitly approve and date a labeled sponsor. Test the message, schedule it and publish the archive/feed using the [newsletter guide](docs/publisher-newsletter.md).

**Mail setup is separate.** The desk's **Send test to self** currently sends only to a configured local SMTP capture and controlled address. Real subscriber delivery requires the publisher's configured subscription Worker, mail transport, separate newsletter confirmations and scheduled trigger. A saved delivery time or local capture does not prove external inbox receipt.

## What runs where

- Meeting capture reads registered official sources, publisher captions and documents. Supported paths include YouTube, Granicus, Cablecast, PrimeGov and other document portals. Source availability varies; Chrome is needed for browser-only readers.
- Configured writers generate and check the recap, article and script. Built-in model picks use Ollama/DeepSeek and Claude; the ordinary weekly story skill requires a signed-in Claude CLI. [Provider requirements](docs/technical-guide.md#writing-and-speech-prerequisites) explain the distinction between the weekly skill and the ordinary article CLI.
- Audio can use Gemini TTS, a separately configured LFM3 runtime, or optional remote GPU engines. **System voice (macOS / Ubuntu)** provides offline speech on those native targets, using macOS `say` or Ubuntu `espeak-ng`. It supplies speech, not a writing model.
- The desk and SQLite data stay local. Published output is a static city website, stories, MP3s, transcripts, chapters, search and feeds. Deploy to your configured host when ready.
- OS user schedules check due city jobs. Newsletter delivery is a separate Worker schedule; it never silently subscribes episode-alert readers to newsletters.

The city desk's **Latest weekly summary** distinguishes newly published desk items, waiting evidence/audio, held items and failures needing attention. Earlier processed items are shown separately. Public deployment still needs its own successful transport and reader check.

## Funding without changing editorial ownership

Funding is optional. An editor may publish a locally priced rate card, booking instructions, a labeled newsletter sponsor and an approved dated site placement. The edition provides public proof of its placement. Invoice/payment links point to the publisher's own service; Brief neither processes payments nor contacts sponsors. Funding-disabled editions contain the same selected editorial reporting without commercial elements. See [Publisher newsletter and funding](docs/publisher-newsletter.md).

## Documentation and verification

- [User manual](docs/user-manual.md): installation, first city, editorial decisions and daily operation.
- [Set up a city](docs/set-up-a-city.md): discovery, rosters, models, voices and hosting.
- [Publisher newsletter](docs/publisher-newsletter.md): first edition, local testing, scheduling, sponsorship and archive.
- [Email sign-up](docs/email-signup.md): consent, hosted sender configuration and delivery limits.
- [Technical guide](docs/technical-guide.md), [architecture diagrams](docs/architecture.md), and [operations](ops/README.md).
- [Staging](docs/staging.md): work on an isolated city copy before changing live output.
- [1.1 acceptance boundaries](docs/release-1.1-acceptance.md): exact artifact checks versus feature evidence, including native validation topology.

Native feature acceptance processed a complete official Denver committee meeting using genuine model calls through an encrypted relay to an already authorized Windows Ollama/DeepSeek 1017 LOW writer. Capture, checks, audio and the operator application ran on their target OS. Actual native clocks triggered candidate newsletter delivery into controlled local capture. This establishes that tested split setup, not bundled local writing models, hosted cron or external subscriber inbox delivery. Signed Mac installation/Gatekeeper/runtime checks are a separate evidence chain. Final release checksums and artifact acceptance must identify the actual 1.1.0 downloads.

## Deployment, privacy and related tools

The example Colorado installations are independently configured public sites. Installing Brief does not change their settings or publish to them. Publication exports only eligible desk content whose current and approved hashes match. Unpublish, rebuild and deploy to withdraw an item, including the last story; verify its old URL, search and feed on the public host afterward.

Public site templates and sign-up pages support Cloudflare Web Analytics; emails contain no analytics. Subscriber addresses are encrypted in the subscription database. Keep backups of data and OS credentials separately. [Privacy and storage details](docs/architecture.md#trust-boundaries-and-storage).

The optional [Townlight shared importer](https://townlight.github.io/manuals/meeting-imports.html) is enabled with `TOWNLIGHT_IMPORT_PYTHON` for Brief's existing PrimeGov and Granicus discovery paths. This does not add all Townlight reader families to Brief's menu or provision another server.

Report issues through [GitHub issues](https://github.com/scottconverse/civiccast-brief/issues). Source is Apache-2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE).
