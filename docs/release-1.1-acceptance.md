# 1.1.0 release: acceptance boundaries and operator handover

This document separates feature evidence from the exact final **1.1.0** package checks. Final build, signing, installed acceptance and delivered-file results live with the release assets in [RELEASE-PROVENANCE.json](https://github.com/scottconverse/civiccast-brief/releases/download/v1.1.0/RELEASE-PROVENANCE.json) and the [release notes](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.1.0). Match their artifact hashes to the actual downloads; this source document is the verification contract, not a substitute for those results.

## Release handover files

| Target | Stable asset |
|---|---|
| Windows 11 x64 | `CivicCastBrief-Setup-1.1.0.exe` |
| macOS 15 arm64 | `CivicCast-Brief-1.1.0-arm64.pkg` |
| Ubuntu 24.04 amd64 | `civiccast-brief_1.1.0_amd64.deb` |

The [1.1.0 release page](https://github.com/scottconverse/civiccast-brief/releases/tag/v1.1.0) identifies the delivered artifacts. The [1.0.0 record](release-1.0-acceptance.md) is historical evidence for that earlier release. Final SHA256 manifests describe the delivered, signed files where signing applies. Package version, source identity and delivered-file hashes distinguish release artifacts from earlier feature-test and unsigned-build inputs.

## Existing feature evidence and its limits

| Outcome | Existing evidence inspected for this draft | Material boundary |
|---|---|---|
| Native operator packaging | Native Mac arm64 and Ubuntu 24.04 amd64 artifacts and installed acceptance records | Feature acceptance and final release-package acceptance have distinct identities; final results belong in the release provenance asset |
| Complete real meeting processing | Official Denver Finance & Governance Committee, March 25, 2025, Granicus clip 16783; 315 caption cues through 704.857 seconds; official minutes | Captions are source-provided. Separate short Whistle transcription evidence is not a full-meeting fresh-transcription claim |
| Actual capable writing | Real per-call DeepSeek 1017 LOW inference through an encrypted run/platform-bound file relay to the authorized Windows Ollama account | Writing was split across machines; no personal provider token was copied to native runners, no bundled local writing account is implied |
| Checked article/script and speech | Normal product checks, explicit local approval/export, native system speech and audio finishing | A held draft or transport failure is not a pass. Mac completion combines identified same-OS evidence across runs |
| Scheduled newsletter content | Funded and funding-disabled editions, actual native launchd/systemd clock invocation of the candidate Worker, real SQLite, HTTPS feed, independent loopback receipts, attempts 1 and no duplicate on the next invocation | Controlled local capture, not external subscriber inbox or Cloudflare-hosted cron proof |
| Mac distribution integrity | Separate Developer ID signing/notarization, Gatekeeper `Notarized Developer ID`, installed signed runtime checks | This checks the exact signed earlier Mac candidate. It is separate from the capable native feature run and not evidence for an unbuilt 1.1.0 artifact |

The native case used a complete short official meeting rather than a fabricated article or a saved model answer replay. The successful Mac status is explicitly `combined_same_os_acceptance_passed` with `single_run_end_to_end=false`; unchanged source and actual earlier mail receipts were reused after hash/content verification. Ubuntu's normal meeting/audio completion and scheduled-mail capture are separate records. Read their actual stage evidence together rather than interpreting a single summary label as a new release.

The native relay and local mail sink are acceptance infrastructure. They are not installed end-user provider/hosting features. A publisher must still configure its own writing services, OS credentials, hosted website and subscriber delivery account. The source repository's existing live-city settings are not a deployment target for a new operator.

## Final artifact verification

The release acceptance record must identify the exact source/tag, required checks, final versioned package identities and final artifact hashes, plus affected installed and signing checks for those files. Windows releases require Scott Converse Authenticode signing/timestamps; Mac public distribution uses the authorized Developer ID/notarization route. Preserve established recovery and data-retention evidence.

The installation instructions and platform claims in the [manual](user-manual.md), [Mac guide](macos-operator.md) and [Ubuntu guide](ubuntu-operator.md) must match the assets actually delivered. A source-only change, finished workflow configuration or uploaded unsigned intermediate is not a completed release. No production subscriber send, city configuration change or live payment is established by the local native capture evidence.
