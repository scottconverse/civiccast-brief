# Public landing page

The project's public marketing page lives at https://scottconverse.github.io/civiccast-brief/.
The repository-owned Pages workflow publishes `website/`; release publication must
coordinate with that workflow so versioned download links point to delivered assets.

Plain HTML and CSS, no JavaScript or build step. Fonts are self-hosted under SIL Open
Font License. The page presents 1.1.0: evidence-linked reporting/audio, the editor
weekly newsletter, optional labeled publisher sponsorship and native operator packages.

- `index.html`: product presentation, platform downloads, requirements and documentation.
- `styles.css`: product typography, colors, responsive layout and keyboard focus styles.
- `assets/shots/`: existing Longmont city-site and local test-desk screenshots. These
  are examples, not screenshots of the new newsletter interface.

## Preview

```powershell
python -m http.server 8790 --bind 127.0.0.1 --directory website
```

Paths are relative and work at the domain root or `/civiccast-brief/`. Check desktop,
mobile, dark color scheme, keyboard focus, local assets and fragment links after edits.

## Release accuracy

Coordinate versioned package URLs and documentation refs with the release owner. Never
present candidate checks as proof for a different build. Keep native acceptance limits
visible: configured model/voice services are separate; workstation inference relay and
local scheduled mail capture do not prove native external-inbox/hosted-cron delivery.
Hosted newsletter delivery requires the publisher's own confirmed list, transport and
scheduled worker. Optional funding must remain optional in product copy.
