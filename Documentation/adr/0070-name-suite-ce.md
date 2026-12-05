# ADR 0070 — The name GS1 Digital Link Resolver Suite CE

| | |
|---|---|
| Status | **Accepted** (4 December 2026) |
| Backlog item | 13.1, the project's and the whole tool's name |
| Decided by | the owner (1 December 2026: the name becomes the suite's with *CE*; 4 December 2026: the spelling *GS1 Digital Link Resolver Suite CE*, with no dash, as recommended). Taken as recommended: the details of section 2. Not taken: *GS1 Digital Link Resolver Suite - CE* with a hyphen, or with an en dash (punctuation in a product name is awkward in tab titles, searches and file names, and the official project writes *GS1 Digital Link Resolver CE* with none) |
| Amends | [ADR 0024](0024-name-and-about.md) §2.1 (the name); [ADR 0019](0019-appearance.md) §7 (the original title) |

## 1. Context

[ADR 0024](0024-name-and-about.md) named the project *GS1 Digital Link Resolver Suite*. The suite is offered to the
official GS1 Digital Link Resolver CE as a pull request, and stays a community edition: free, open source, maintained
by its community and not by GS1. The official project's name ends in *CE*; the suite's did not, so it read as a
different kind of product, perhaps a commercial one. The owner asked for *CE* in the name before the pull request is
opened.

## 2. Decision

1. **The project is called GS1 Digital Link Resolver Suite CE**, *CE* standing for *Community Edition* as in the
   official project's name. It replaces *GS1 Digital Link Resolver Suite* everywhere ADR 0024 §2.1 put that name: the
   README, the documents, the scripts' messages, the default privacy notice of the twelve languages, the pages' default
   title (the portal, the home page, the resolver's pages, `RESOLVER_PRODUCT_NAME`'s default), the About page, and
   the tests. It is a product name and is not translated. `Documentation/history.md`, the CHANGELOG's earlier entries
   and the earlier ADRs' decisions keep the names of their time.
2. **An operator's title is kept**: an appearance whose stored title is a former default — *GS1 Digital Link Resolver
   Suite*, as *GS1 Resolver Community Edition* before it — was saved with the title left empty, and is read as the new
   default, its colours and images kept (`appearance.FORMER_TITLES`, and the same list in
   `web_server/src/web_pages.py`; [ADR 0019](0019-appearance.md) §7). Any other title is the operator's and is shown
   as stored.
3. **What the official project's integrations read keeps its name**, as ADR 0024 §2.1 item 3 decided: the resolver's
   description file (`"name"`) and the titles of the resolver's and the data entry API's OpenAPI descriptions stay
   *GS1 Resolver Community Edition*.
4. **Nothing else changes**: the repository's address, the services, their names and settings, the stored data, the
   e-mail messages' texts (they name the installation by its title, not the project). The images of the user guide
   are regenerated, since the portal's header shows the title. The repository's description on GitHub is changed by
   the owner.

## 3. Consequences

- An installation updated with `git pull` and `docker compose up -d --build` shows the new name wherever it showed the
  former default; an operator's own title is not touched.
- Search engines and bookmarks see a new page title; the addresses are the same.
- The pull request to the official repository carries the final name.
