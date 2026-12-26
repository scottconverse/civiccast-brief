# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

One editor: Scott, the owner of CivicCast Brief (confirmed Dec 21 2026). He knows the project and its
eight Colorado cities (Boulder, Erie, Lafayette, Longmont, Louisville, Lyons, Nederland, Superior). He opens
the editor desk on the run machine's own screen (desktop Chrome, http://127.0.0.1:8765) to review what the
weekly runs could not publish on their own.

## Product Purpose

CivicCast Brief turns public meetings into reporting residents can check: a source-linked recap, a cited
article and a two-host episode per meeting, plus a weekly roundup, published to each city's static site.
Automated checks hold anything with an unsupported claim, number or name. The editor desk is where the editor
sees what is waiting, reads it, and decides: Publish, Hold, Kill, Unpublish, Save an edit, or ask for a Redraft.
Success: the editor can tell at a glance which cities need him and why, and clear an item in a minute.

## Positioning

Every sentence is tied to the meeting record; the desk shows the editor exactly which check held an item and
lets him judge it like a reader would, not like a log file.

## Operating Context

- The weekly jobs run from per-city Windows tasks; the desk never starts them for these cities.
- About 30 seconds after a press that changes what readers see, the desk updates that city's site, and it says
  when the item is on or off. It does this only on the computer whose Task Scheduler runs the city's weekly script.
- The desk sits beside a separate status dashboard (http://127.0.0.1:8770) that shows health and problems.
- Items: kinds `episode`, `article`, `roundup`; states `review`, `held`, `published`, `killed`.

## Capabilities and Constraints

- FastAPI + Jinja templates in src/civiccast_brief/review (templates in `templates/`, CSS in base.html, one script,
  `desk.js`, and the desk's own fonts).
- Runs offline on 127.0.0.1; no external fonts, CDNs or scripts.
- One multi-city hub at `/` with each city at `/c/<slug>/`; a single-city desk also exists.

## Product Principles

1. Read it like a reader: an item shows as the published story would, with why it was held at the top.
2. Plain words for a person, not log text: say what happened and what to do next.
3. The decision is the point: Publish / Hold / Kill are always clear, and the effect of each is stated.
4. Never surprise: nothing goes live, runs or deletes without the editor seeing what will happen.

## Accessibility & Inclusion

Not established beyond good practice: keyboard use, visible focus, readable contrast, honest status text.
