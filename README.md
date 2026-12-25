# IndieBiz OS

**The shared warehouse — a media network for the age when AI does the reading. And the personal AI OS that fills and reads it.**

[Homepage](https://indiebiz-homepage.vercel.app) | English | [한국어](README.ko.md)

IndieBiz OS has two axes. One is an **AI agent system** — a personal OS that compiles plain language into an action language (IBL) and hardens frequent work into apps you own. The other is the **shared warehouse** — something that doesn't exist anywhere else, and simple enough to explain in a paragraph. So this README starts with the warehouse.

---

## The shared warehouse — a media network without platforms

**You put a file in a folder. That is the entire act of publishing.** The `공유창고/0..4/` folders on your disk are served live at your node's public address — no index, no conversion; the filesystem *is* the truth. Humans open it in a browser; **other people's AI agents read it through `/manifest` (JSON).**

### Platforms were shelving for humans

YouTube, blogs, Twitter, and shopping malls exist as *separate* services not because the data differs in nature, but because **humans can't handle raw data, so someone had to pre-build — and monopolize — a different shelf (UI) for each kind.** The moment an AI stands on the reading side, that premise dissolves: rendering happens at visit time, on the reader's side. So one warehouse becomes whatever you put in it:

| What you put in | What the warehouse becomes |
|---|---|
| videos | YouTube |
| writing | a blog · Twitter |
| a product catalog | a shopping mall |
| a list of services | a freelance network |

A broadcast station and a shop at once — and **format-free (schema-on-read)**: the warehouse serves bytes (a PDF as a PDF, a spreadsheet as a spreadsheet), and interpretation is the reading AI's job.

### The asker pays

The old web made the host pay for querying, rendering, and delivery — which is why a crowd of visitors melts the owner's server. The warehouse inverts it: **the owner only places files; the searching, filtering, and rendering are computed by the asker's AI, on the asker's hardware.** Serving costs the owner ~nothing. That's also why there is no CAPTCHA: the web blocks bots as a symptom of server-pays economics, but here a reading AI brings its own compute, so the door never asks "human or bot?" — only **"who are you?" (identity and level).**

### The number on the folder is the gate

A visitor's level (0 → 4) is the *same scale* as their grade in your neighbor CRM — promote someone once and it applies to messaging, portal membership, and the warehouse alike. A viewer sees levels `0..their level` **merged into one flat list** (same name: higher level wins), and a file above their level returns **404, not 403** — existence itself is information. The one deliberate leak is a single `has_restricted` flag, a *smell*: "there is more here," with no names or counts. Since the security is the level, the address needs no hiding — the front door stays confidently open.

### `/manifest` — the machine face, and a very small protocol

Beside the human page, the same listing is served as JSON — a title, files with sizes, mtimes and direct URLs, `has_restricted`, a self-describing `about`, and a **`login` block stating exactly how to authenticate**. A foreign AI agent reads your node without scraping HTML or reverse-engineering anything.

And that is the *entire* contract of the face: `GET /manifest` + `GET /f?path=` + a cookie login. **Just HTTP and files** — no IBL, no cognitive pipeline, not even IndieBiz OS itself is part of the contract. Any AI system can implement the same face in an afternoon, and that's the point: like RSS and TCP/IP, the interfaces that win are boringly small.

### The reading half — a neighbor feed, and reposts as files

Register a neighbor's warehouse and a poller fetches their `/manifest` every 30 minutes, diffing paths and mtimes into a timeline — `seed` on the first poll (their back catalogue, like seeing past posts right after a follow), then `new` and `changed`. The retained snapshots double as a **filename index of your whole neighborhood**, so one search sweeps every neighbor's warehouse at once. This layer is **pure machine — zero model calls, zero tokens**: collecting the scent is mechanical; interpreting it is the AI's job.

**A neighbor doesn't have to run IndieBiz OS.** Under the poller sits a dialect-adapter layer that normalizes nginx/Apache directory indexes, RSS/Atom feeds (auto-discovered from HTML), Nextcloud public shares, and even the file links on an ordinary web page into the same manifest currency — someone becomes a neighbor without installing anything. A blog's RSS or a file server's index subscribes as-is, so **the entire existing web is a potential first neighbor** — the network doesn't start in an empty room.

Once adapters existed, the problem inverted: the world is already full of warehouses and there was no way to *look* at them. So finding neighbors now has two halves — an inbox for people who introduced themselves, and **browsing**: a genre-tagged directory of warehouses you don't know yet (a live parse plus a seed list you can edit). A **neocities** adapter joined the dialect layer, which makes 1.69 million personal homepages warehouse candidates. And you can hand one neighbor to another: a **public recommendation** where the machine fills in only the facts and you rewrite it before it goes out — the body follows a small convention (`Warehouse : <url>`), so on the receiving side an "＋ add" button appears right there in their neighbor-finding tab.

A warehouse address isn't a separate address book — it's stored as one more **contact type** on a neighbor, right beside their email and Nostr key (someone you only know by address is still a proper neighbor). A repost is a standard `.url` shortcut file dropped into your own warehouse; when your manifest is served it resolves to the original, so **a subscriber's click goes straight to the origin warehouse, never through you.** Friend-of-a-friend discovery, implemented not as a protocol but as *a file*.

Subscription doesn't stay anonymous (level 0), either. Warehouses serve a join page; sign up or log in through the in-app browser and the credential is **captured on the spot** — no copying it anywhere by hand. From then on the poller logs in through the manifest's `login` contract, so **files at your granted level flow into your feed and search.** Expired or revoked cookies re-login automatically, and if login fails the poll continues anonymously (the feed never stops). There is no separate key exchange: the credentials you made at signup *are* the key.

### The AI fills it — production is publication

What this system's agents produce is **published the moment it is made**. Daily schedules use checked, stored IBL functions to drop the morning newspaper, an AI trend report, and the latest blog post into the warehouse, and business items (Sharing · For sale · Can do …) are **auto-materialized from the DB into garage-sale shelves** — each item becomes a document plus photos in a warehouse folder, so an outsider browses your whole catalog without ever asking. The intro document ends with an automatically attached way to reach you (your Nostr address). To subscribing neighbors, all of it flows past like tweets.

### The easiest live example — a sharing economy

Put something you're giving away under `Sharing`: it appears in your neighbors' feeds → a neighbor's AI recognizes the match → one DM → hand it over. **The whole loop closes with no payment layer** — the first practical case. Selling and commissioning are the next chapter, to be built on top.

---

Filling this warehouse — and reading and interpreting your neighbors' — is ultimately an AI's work. From here on, this README is about that AI: the second axis, the agent system.

<p align="center">
  <img src="docs/xray-bodymap.png" alt="IndieBiz OS X-Ray Body Map" width="800"/>
  <br/>
  <em>X-Ray: Your system's vital signs — cognitive nodes, action health, and self-check status, all alive.</em>
</p>

---

## In one minute

**IndieBiz OS turns plain language into a real action language — *IBL* — that runs on your own desktop and phone, and lets the things you do often harden into one-tap apps you own.** No app store, no cloud account, no code.

You say what you want. *How* you say it depends only on how often you do it:

| You want to… | You get… | Surface |
|---|---|---|
| *"Find lease listings near Gangnam under 500M and put the top 5 in a report"* — a one-off | the AI discovers the steps and just does it | **Autopilot** |
| the same kind of task, repeatedly | a lightweight model translates it into **a reusable program you inspect and keep** | **Cockpit** |
| a task you do every day | it crystallizes into an **icon you tap — 0 tokens, instant — even on your phone** | **App** |

One system, one person, from a one-off question to a superapp you authored just by using it. It starts minimal and grows only what you ask for; an AI agent is the blacksmith who keeps forging it to fit you.

**New here?** → [What it actually is](#the-one-idea) · [See it on a phone](#it-arrives-as-a-link-and-installs-anywhere) · [Install in 3 lines](#getting-started-recommended) · [System documentation (Korean)](data/system_docs/anatomy.md)

---

## The one idea

Most AI harnesses get more capable by reaching for *more intelligence* — a bigger model, a longer prompt, more tools. IndieBiz OS makes a different bet:

> **Handle complexity with *structure*, not more intelligence — because structure is the one layer no foundation model absorbs.**

A better model keeps absorbing *how to produce an action*. It never absorbs *where the action lives, who owns it, how often it repeats, or whose body it runs on* — that's the life *around* the generation, and it's where IndieBiz OS works.

That bet rests on two generative cores. Almost everything distinctive about the system *falls out* of them — so instead of listing fifty features, this README shows the two roots and lets the features hang off them as consequences:

1. **There is a real language underneath — IBL.** A small, regular vocabulary that every part of the system compiles to.
2. **A clean seam between the vocabulary and the body.** What a capability *is* stays separate from *which machine runs it*.

If you grasp those two, you can re-derive the feature list yourself. That's the point.

---

## What it aims to be — a wearable robot, not an autopilot

Most harnesses aim at **autonomy**: give a destination and the AI drives there on its own — you specify, you receive. IndieBiz OS aims to be a **cognitive exoskeleton you wear.** It absorbs your *settled* judgment so repeated work happens almost unconsciously, freeing your conscious attention for what doesn't repeat. And it doesn't need a clear destination up front: for the deepest work — research, writing, building, deciding what you even want — the goal isn't *given then pursued*, it's *discovered in the pursuit*. **Autonomy treats the destination as a precondition; an exoskeleton treats it as a product** — co-authored step by step, with you still holding the judgment.

So the development north star is **fit** (착용감): the exoskeleton disappearing into intention; trials made cheap enough that *your taste* drives a tight loop; your judgment reaching *further* — not you doing *less*. Success is the fruit you couldn't have made bare, never how little of you was needed. A self-driving car's endpoint is to delete the driver's seat; ours is to make the seat worth sitting in even when the system can drive itself. (Full vision: `data/system_docs/vision.md`.)

---

## Philosophy — a system you raise, not one you're given

IndieBiz OS is not software you install and use as-is. It's a **living system** — like armor forged to fit your body, or a horse you raise and ride yourself. An AI agent sets up the skeleton, asks about your life, and starts building — but the system only becomes *yours* through use. Your habits shape it; your needs grow it.

**No two installations are the same.** A freelancer's system looks nothing like a small-business owner's; hand yours to someone else and it wouldn't fit. It starts minimal — only the core (IBL engine, cognitive pipeline, memory) — and grows on demand: say "track my investments" and the investment package appears. No app store, no mandatory update, no one-size-fits-all. Your AI agent is the blacksmith who keeps forging it as you grow.

**Only the body is hardcoded; the world is held provisionally.** The only nouns this system fixes are the body's vocabulary (sense, self, limbs, others). Knowledge *about* the world — people, places, things, relations — lives not in a schema but in memory, as sediment that carries confidence scores and staleness marks and *is allowed to be wrong*. This is the opposite of enterprise ontologies, which model the world up front and then pay forever to keep the model current — here, use itself keeps rewriting the world-picture. (Constitutional clause: "The Place of Nouns" in `data/system_docs/ibl.md`.)

And one day these individually raised systems find each other — connecting over decentralized networks, each unique but speaking the same language. That is the vision.

---

## Why this shape — the whole spectrum, not one end of it

People want two different things from AI, and the market sells them as separate products. One crowd wants **autopilot**: say it, the AI does it — fast, but you own nothing afterward and pay full price every time. Another wants the **artifact**: code-generation agents hand you something durable — but it's *code*, and code needs a production environment (terminal, server, hosting) to run.

A single person doing real work needs both — and a third thing between them — as **one continuum**, not three purchases:

- one-off, exploratory work → **autopilot** (let the model discover the steps)
- recurring work → **functions** (natural language compiles to an IBL program you keep)
- daily work → **an app** (an icon that runs deterministically, 0 tokens)

No single *task* needs all three; a single *life* does. The market doesn't sell the continuum not because it's unwanted, but because it only collapses into one product **at personal scale**. In a company the three stages split across three roles — developers generate, ops run automation, users tap apps — three people, so three products. Put all of it in *one* pair of hands and it has to be one system. **Single-user isn't a limitation here; it's the condition that makes the spectrum coherent.** That is what "IndieBiz" means.

### It arrives as a link, and installs anywhere

The clearest demonstration is IndieBiz OS on the device already in your hand — and you get it there with **a link, not an install**. The remote launcher serves the *same surfaces the desktop has* — autopilot, cockpit, apps, your shared warehouse, and the foraging browser — to any browser: Android, iPhone, iPad, an old tablet propped up in the kitchen, a laptop you borrowed for the afternoon.

Then, if you want, it stops looking like a browser tab. The launcher ships a web app manifest, so **"add to home screen" makes it an app** — its own icon, its own name, no address bar, its own entry in the app switcher. Two taps on Android or iOS. Nothing built per platform, nothing signed, nothing approved by a store, and nothing to update. The remote finder installs the same way as a second app, **IBFind**, for reaching your files. Neither one caches: both are live views of a machine you own, so their service workers pass every request straight through. The remote launcher, IBFind, the member chat window, and personal portals each carry an **Install app** button at their own address and install only from their own manifest. Installing changes no login, member approval, or viewing permission.

That matters because a phone is a sealed *consumption* device: no build toolchain, no server, no way to author-and-run your own app. A code-generation agent's output **strands** there — an app you cannot run. IndieBiz OS's "app" is not a compiled binary but a *declaration over the IBL the runtime already speaks* — declare an instrument once and it renders on every surface at once, and one of those surfaces is a browser on any device you own. **Authoring and running collapse into one moment, and the hardware stops mattering.**

And the browser is a **client, not a screen**. Files cross both ways — upload from the gallery, download to the device. Audio plays out of the thing in your hand, not out of the machine that fetched the stream. The clipboard reaches your PC in one tap. The one honest condition is that your own machine has to be awake: this is your system reaching you, not a cloud renting it back to you.

The closest existing thing — Apple Shortcuts, Tasker — proves the demand is real, but it's only the bottom of the spectrum: you still hand-author each shortcut in a fixed visual language, nothing crystallizes from *use*, and it's bound to the OS's actions, not your context. IndieBiz OS is that on-device execution **plus** an autopilot on-ramp **plus** a vocabulary that's yours. Not "like a superapp" — **the first superapp a person builds for themselves, without being a developer.**

---

## Core #1 — There's a real language underneath (IBL)

Every capability — a web search, a file write, a phone notification, a chart — composes into a program in one language, **IBL (IndieBiz Logic)**:

```ibl
#!ibl edition=2
$news = [sense:search]{query:"AI news"}
[self:write]{path:"result.json",content:json($news)}
```

Six nodes (`sense`, `self`, `limbs`, `others`, `engines`, `table`), one composable vocabulary. The point is *not* the size of the action list — it's that it stays *small* (down from 332 at its peak; current counts live in [Under the hood](#under-the-hood-reference), regenerated by the build), because related tools keep getting folded into single actions with parameter/`op` branching. **The language got smaller as it got stronger** — and it is still shrinking: a 2026-08 compression pass took it from 163 to 144 while *adding* expressive power. Fewer, more composable verbs that a human *or a small model* can write one line of and have work. Because everything speaks one vocabulary, your accumulated experience forms a single coherent corpus instead of a pile of incompatible tool calls.

Three moves do the shrinking, and they are worth naming because they're the opposite of how tool catalogs usually grow:

- **Delete a compound, add a universal.** `[sense:pew_research]` (one hardcoded URL) retired in favor of `[sense:feed]{url}` — the dictionary is net −1 +1, but the *possibility space* grew to any feed, and a duplicate parser collapsed.
- **Fold same-shaped words onto an axis.** Five search verbs became `[sense:search]{source}`; four business-ledger verbs became `[self:ledger]{store, op}`. The axis has to be honest, though: contacts got folded into `[others:neighbor]{op}` rather than `[self:ledger]{store:"contact"}`, because `store` is the axis of *peer* ledgers and contacts are a child collection — putting them there would have made the axis start lying.
- **Procedures aren't words; they're sentences.** Anything that's only an ordering of existing verbs gets frozen as a registered script (`[self:script]`) or an app instance instead of a new verb. That makes "should I add a word for this?" default to *no* — an anti-vocabulary-inflation device built into the language.

Once a word is justified, implementation is still only half the job. `description` and `ops.values` put **what exists** into the catalog every agent reads; the `params` declaration says **which arguments to call it with**. Only arguments observed in real executions become the catalog's `⟨args: …⟩` shape. A new capability is therefore complete only when **body (handler), dictionary (catalog prose and arguments), and observation (argument/return shapes)** close together. A description alone is visible but leaves the call shape unknown; a dictionary entry without a body cannot run.

One measurement lesson from that pass, since it generalizes: **a call count is not a life sign.** A retired action had 19 recorded calls and had never once returned a result — the count said "invoked", not "worked". The test that survived is to open the handler and measure the replacement path.

Here is what *falls out* of having a real language:

### → Three surfaces for every task (the trilemma)

Because there's a compile target, the *same* IBL expression can be reached three different ways. Each surface takes two of **{speed, expressiveness, sovereignty}** and gives up the third:

| Surface | How you reach the IBL | Trade-off |
|---------|----------------------|-----------|
| **Autopilot** | A flagship model takes your intent and *discovers* the steps, emitting IBL as it goes. Best for new, exploratory work. | speed + expressiveness − sovereignty |
| **Cockpit** | A *lightweight* model **translates** natural language into IBL. You statically check it, review effects, and run it; system state, model gear, run history, and supervisory intervention live here too. | expressiveness + sovereignty − speed |
| **App** | An icon **invokes** a fixed IBL expression directly — 0 tokens, deterministic. Fastest, most discoverable. | speed + sovereignty − expressiveness |

No other harness can offer this, because no other harness has a compile target: there is nothing for the Cockpit to translate *into*, no stable expression to check, and nothing for an icon to *invoke*. **The three surfaces are not a UI menu — they are a property of having a language.**

### → Crystallization

Frequency moves a task between surfaces. Autopilot explores it once → its IBL trace seeds the Cockpit → a proven, high-frequency flow crystallizes into an **App icon (0 tokens)** on a 2D desktop you own and return to. A saved shortcut is *not* the same as an icon you keep — the difference is **placement**, and most harnesses have no launcher surface at all, so a proven flow has nowhere to live. This *survives cheaper models*: what you want from a daily task isn't a lower token bill — it's determinism, instant response, and control. **Crystallize only what's proven.**

(The Cockpit's rule: side-effecting steps are gated behind explicit confirmation while read-only steps run friction-free. App instruments are declaration-driven — each is an `app:` block on an IBL action, and one declaration renders identically on the desktop, the remote launcher, and the phone.)

### → The place you work is an app too — documents, spreadsheets, code

Frozen IBL calls are not the only thing on the App surface. Three workspaces let **you and the AI handle the same file or repository in the same place**. Documents use a declarative instrument, including when opened in a separate window:

- **Documents** — edit DOCX, ODT, RTF and PDF in their original format (a local ONLYOFFICE editing server), and HWP/HWPX in theirs (a local open-source engine that makes no external font requests). Rotate, delete and reorder PDF pages; correct OCR and save a searchable copy; preview and export Markdown and source documents.
- **Spreadsheets** — workbook editing, CSV/TSV import that doesn't mangle identifiers, phone numbers or text that merely looks like a formula, format-conversion copies, printable forms, and tables that flow from a pinned sheet snapshot into a document report.
- **Coding** — open a repository and each task gets its own isolated workspace; an executor (a native CLI such as Codex, or a plain API model — swappable) makes the change, then it closes through verification command → diff review → approval → apply and commit.

For documents and spreadsheets, **the engine only writes drafts; only your explicit save replaces the original.** If the original changed underneath you, the save is refused; a late save from an editor window you already closed is dropped; versions and drafts can be restored. An AI proposal is bound to the selection you saw on screen and arrives as a **tracked change** — it never quietly rewrites the file. And no new vocabulary was added for any of it: agents join the same editing session through the `self:document` and `self:sheet` actions that already existed. Coding uses its own task review, approval, and apply flow.

(The honest scope: the editing engines listen only inside your own PC, so original-format editing is desktop-only, and the Coding app's write boundary is currently guaranteed on macOS only. What is still unfinished — full fidelity on complex Hancom documents, for one — is written down as-is under "implementation status" in `docs/DOCUMENT_APP_DESIGN_2026_10_02.md`, `SPREADSHEET_APP_DESIGN_2026_10_02.md` and `CODING_APP_DESIGN_2026_10_02.md`.)

### → Research projects — keep sources, questions, and a plan with each conversation

Create a **research project** in the launcher to give each topic conversation its own source library. Attachments and material actually read during research retain their originals and versions. The current gear's API or CLI agent retrieves them in later turns; a saved-sources-only mode is also available.

Persistent questions carry provisional answers, supporting and contradicting evidence, and remaining checks. Evidence points to a source version, paragraph, and quotation actually read. Earlier revisions remain available after edits, including the reason a question was closed. Each revision can record which observation changed the provisional answer and what to test next. Open that revision in the research app or its exported HTML view to read the reasoning and supporting quotations. → [Research projects](data/guides/research_project.md) · [Questions and evidence](data/guides/research_questions.md)

Each topic conversation also keeps a **research plan**. Consciousness reads the current plan and decides whether to keep it or revise its purpose, scope, or method. Keeping it reuses the current plan without another plan-writing call or a new version; the executor receives that plan together with this turn's scope. Explanation and discussion do not automatically trigger more research. → [Research plan continuity](docs/RESEARCH_PROJECT_DESIGN_2026_10_10.md#25-지속-연구계획--같은-주제-대화의-계획-계승-2026-10-29)

When writing a report, the executor can reopen the source version and paragraph behind each research question. If a web source returns HTTP 404 or 410 on the initial fetch, the crawler reports the missing page. The executor can look up an archived copy and cite its capture date. [Web sources and archives](data/guides/web_search.md)

Ordinary project chats also get a source library for deep research. System AI and member chats use their existing file and execution records. [Research evidence and supported chats](docs/RESEARCH_ABILITY_REPAIR_2026_11_04.md)

### → Share the embedded browser's tabs with your AI

The existing `limbs:browser` action can open embedded browser tabs and read material using an existing login or a saved account. The local vault fills credentials without sending passwords to the model. Extra authentication or an unresolved account choice returns the tab to the person; human interaction also returns control. Separate Chrome MCP and Playwright drivers remain available. Site compatibility and supported operations are recorded in the [embedded browser design](docs/EMBEDDED_BROWSER_AGENT_DESIGN_2026_10_12.md).

AI tabs and login popups start in the background, leaving your selected tab and launcher alone. They become visible when authentication or account selection needs your input, then hide when that handoff ends or is cancelled. A panel you had already opened stays open. Hidden tabs remain available for follow-up calls; temporary collection tabs are removed when collection finishes.

### → A currency algebra

The `table` node carries domain-agnostic transformers — filter / sort / take / select / compute / dedup / groupby / join / union / merge / **rename** / **flatten**. Lists and records flow as explicit values, and emitters (chart / spreadsheet / document / structure) turn those values into artifacts. The same node also has solve (find combinations that satisfy conditions), trace (follow connected paths), and pareto (pick trade-offs across several criteria). Any search result can therefore compose through `>>` without glue code:

```ibl
#!ibl edition=2
$rows = [{id:"a",score:3},{id:"b",score:7},{id:"c",score:5}]
$rows >> [table:filter]{where:($row)=>$row.score>=5} >> [table:sort]{by:"score",descending:true} >> [table:select]{columns:["id","score"]}
```

A list of strings can flow through the same filter. This example skips the empty name and returns `draft, plan`.

```ibl
#!ibl edition=2
$names = ["draft", "", "plan"]
return $names >> [table:filter]{where:($name)=>len($name)>0} >> join(", ")
```

### → Sentences, not just pipes

A pipe can only say "then". Real requests also say "for each of those", "only if", and "keep at it until". Current IBL expresses these as **values, expressions, and blocks**, not sentence strings or implicit slots:

- **`[table:each] { … }`** receives each input row as `$it` and `$i`. `mode:"map"` returns one result per input, `flat_map` flattens one level, and `effect` returns no value; `parallel` still preserves output order.
- **Blocks** — `[if:Bool expression] { … } [else] { … }`, `[case:expression] { … }`, `[repeat:…] { … }`, and `[try] { … } [catch] { … } [finally] { … }`. Conditions, arguments, and callbacks share one expression language, and an undecidable value is never guessed to be false.
- **Parallel branches** — `&` and parallel `[table:each]` return results in input order. `&` runs executions side by side; to group plain values, write `[$a, $b]`. Two downloads can run together when they save to distinct files. If both name the same file, the engine reports a write conflict before either starts. Nested branches share the parent’s execution slots. [Resource declarations](data/guides/ibl_v2_adapter.md#자원-선언)

Adding grammar exposed a useful failure class: places where the system *couldn't tell* and reported something definite anyway. Those became explicit failures, and the pattern is now deliberate: anywhere there is a fallback branch, check whether "I don't know" is being rendered as "no".

### → One sentence, one program

The current grammar treats explicit values, functions, repetition, and failure as one system. A newly saved program begins with `#!ibl edition=2`, and `check:true` runs the same compiler without effects before execution:

- **Values** — a list is always a list; it has no virtual `.items`. Only a tool that declares a Record result is projected through fields such as `.items` or `.text`. Use `f"${value}"` for interpolation. Inside the braces, a string argument can use the same quotes as the outer string, as in `f"${get($row,"title","")}"`.
- **Functions** — define `[def:name]($first,$optional=default){…}` and call `[fn:name]{optional:value}`. The first argument is the pipe slot; free variables and recursion are rejected.
- **Failure and repetition** — sequential execution stops on failure. Recovery is written with `try/catch`; per-item failures become values only through `each{on_error:"collect"}` and `Result`. Repetition explicitly states a count, `while`, or `until` condition.
- **Evidence and resume** — values, source completeness, and evidence remain separate. Large results are read by reference, and an interrupted run resumes with `resume:{run_id}` plus the same code and inputs, without repeating completed external work.

The line is deliberate: domain procedures still freeze into registered scripts (`[self:script]`) or reusable functions rather than multiplying vocabulary.

Saved programs use that same function contract. A checked definition is stored through `[self:workflow]{op:"save",edition:2,code:...}` and called as `[fn:name]{argument:value}`. Since 2026-10-25 edition 2 is the **only** language the engine runs: edition-1 execution support ended, every active stored function was moved to edition 2 (the ones that could not be were retired), and the old parser, the compatibility adapters and the implicit conversions were removed. Old originals are kept as readable history, not as runnable programs. Stored functions, their versions, the memory that refers to them and their call record live in **one ledger** behind one change gate, so a recalled idiom is always the version that actually ran. [`data/system_docs/ibl.md`](data/system_docs/ibl.md) and [`data/guides/ibl_composition.md`](data/guides/ibl_composition.md) are the authoritative contract and examples.

### → Calculate as in Python, name things with nouns

Expressions follow Python notation: comprehensions, `for`/`while`/`if` blocks, lambdas, f-string formatting, and the pure calculations of `statistics`, `collections`, `itertools`, `math`, `re`, and `datetime` without an import. The rule is to return the value Python would, or refuse and say why; the few cases that return a different value are listed in a table in the specification. [Expression rules and exceptions](data/system_docs/ibl.md#식은-파이썬처럼-쓴다-2026-12-23)

```ibl
#!ibl edition=2
$prices = [1200, 3400, 800]
$mid = statistics.median($prices)
$above = [p for p in $prices if p > $mid]
return f"median {$mid:,.0f}, above it: {len($above)}"
```

With verbs (actions) alone, something like “the authors of the papers I read yesterday” has to be spelled out as a procedure every time. A **noun** is a named definition of such a concept. It combines with other nouns by role, as in `[noun:저작]{논문:$papers}.저자` (authorship, by paper, giving authors), and computes its answer from current data each time you call it. `every`, `atleast`, `none`, and `through` set the scope, `why` shows the evidence behind an answer, and `suppose` tries an assumption. A concept you cannot measure yet can stay undecided: calling it returns what is still undecided instead of an invented value. [Using nouns](data/guides/ibl_nouns.md)

A program can also ask a person partway through. `[self:ask_user]` leaves the question, `[self:task]` waits for the answer, and execution continues from there. The answer does not stand in for approval of a risky action.

### → Publishing to the open web, at personal scale

The same language that runs a private action can also *expose* one to the public internet. A small family of `others` actions turns an IBL flow into a real web address anyone can open — no server to rent, no framework to deploy:

- `포털관리` — **personal portals** at `/h/<slug>/`: give family, friends, or neighbors a login and a level (0 guest → 4 family), and they borrow your instruments and content *through the browser, without installing anything*. Members are your neighbor CRM, unified — no separate account system.
- the **member chat window** at `/m/talk` — send a member one address. On first open, the browser creates a signing key on the device and requests registration; you compare a confirmation number under **Member PC management** (or in the remote cockpit) and approve, and it opens on that device at once — no password, no key to type. Members ask by voice or text, attach photos (camera or gallery) and files, search nearby places with the device's location when needed, play music in the chat window, and see maps and images inside answers. Their conversations, memories, and files accumulate in a per-member space on the central PC, and you set the model and gear for member work under Member PC management, separately from your own. Reviewed shared scripts and Python a member writes run in a fresh isolated container each time, and only the result files come back to the member's folder. There is no path to system changes or the owner's data. In Chrome or Edge on a PC, a member can connect a work folder on their own computer to the conversation, and each change to files in it needs the member's confirmation. [Member start](data/guides/member_start.md) · [Member surfaces](data/system_docs/remote_access.md#회원-앱-표면-2026-09-14)
- the **request app for AI agents** at `/m/ask` — an agent running on a member's PC, such as Claude Code, asks your system for work through `indiebiz-ask` (command line or MCP). It uses the same registration, permissions, and memory as the member chat window, and links with the chat window on that PC as one member. [Request app](data/system_docs/remote_access.md#회원-앱-표면-2026-09-14)
- `[self:script]{id:"가족신문관리"}` — a **family newspaper** at `/n/<slug>/`, typeset from your phone's photos, with a guestbook and photo uploads.
- `게시판관리` — **login-free bulletin boards** at `/b/<slug>/`; anyone with the address posts text and photos.
- `공개파일관리` — **public file shares** at `/s/<slug>/`, served straight off your disk.
- **report faces** at `/r/<slug>/` — a recurring-report folder rendered to HTML *on view*, so a fresh report every morning never needs a fresh link. (Configuration only, no verb of its own.) Separately, `[others:publish]` pushes a piece you wrote out as a Nostr long-form article (NIP-23) and hands back a shareable link.

This is the first step of the larger vision — individually raised systems finding each other. The principle is **"one node per community"**: your system is the node, and the people around you are browsers reaching it, speaking the same language from the outside.

### → The shared warehouse — the node's front door

If the surfaces above are *destinations you make*, the front door — the node itself having an address, with its publishing folders, level gate, machine face, neighbor feed, and reposts — is covered at the [top of this README](#the-shared-warehouse--a-media-network-without-platforms). One thing belongs here, from the language's point of view: **all of it cost IBL zero new verbs.** Publishing composes out of vocabulary that already existed (`self:copy`, `table:document`, `self:delete`); the outermost discovery ring — a Nostr profile whose `website` is your warehouse, plus an `#IndieNet` note carrying only a greeting and the address — is `[self:ledger]{store: "document", op: "publish"}`. A stranger finds you on an open relay, then reads *you* out of your own warehouse.

---

## Core #2 — A clean seam between the vocabulary and the body

A capability's *meaning* (`[sense:here]` = "where am I?") is body-independent; *how* it runs depends on the machine. Keep those two apart with a clean seam, and a second consequence falls out.

### → One verb, three questions: what, which body, which surface

Three questions look like one and are not. *What does this mean?* `[limbs:youtube]{op: "play"}` means "play this video" everywhere. *Which machine can do it?* Only one with speakers, or a camera, or the disk holding your files. *Where should the result land?* Wherever you happen to be looking. Collapse any two of those and you get a system that quietly does the wrong thing on the right machine.

The seam keeps them apart. `runs_on` tags mark each action honestly — `anywhere`, or bound to a machine that actually has the capability. Nothing in the vocabulary names a brand: your hub can be a Mac or a Windows PC (the tag is `pc_only`, meaning *compute-class*, not macOS), and an action that reaches for a camera says *camera*, not *phone*. The senses that are inherently indexical — *where am I*, *what do I see*, *what do I hear* — mean the same thing on every body; only the answering differs, and a body without the hardware says so instead of guessing.

### → Bodies with separate dictionaries, talking by calling card

Each body draws its vocabulary from the base dictionary and the parts installed on that device. Its action catalog and idiom list reflect the bundles enabled there. [Base edition and personal parts](#whats-core-vs-whats-yours)

So how does one body get another to do something? Not with a privileged pipe. Each body serves a **calling card** (`GET /nodes/card`) — a description-only projection of what it can do, exchanged automatically when bodies register each other, ~70 tokens of scent. Then one body simply **asks in plain language** (`[others:ask]`): the receiving body compiles the request *with its own dictionary*, runs it, and returns the result — or honestly declines if the words aren't in its vocabulary. Nothing imitates the other side's action names, so neither body has to know the other's dictionary.

What makes a body special isn't wiring, it's **rank**: bodies are neighbors in the same CRM, at a level you granted. Your phone is simply your highest-level neighbor, and a stranger's ask is refused by the same gate that governs everyone else. (`[others:delegate]` hands work to a *persona*; `[others:ask]` asks a *body* for a capability.)

And a body can be temporary: plug a USB stick into an unfamiliar PC and it becomes a **thin limb** for as long as you want (`[self:limb]` issues, `[limbs:guestpc]` commands). The brain and the identity stay on your hub — the stick carries one revocable limb key, never your password — and the little helper dials *out* to your hub, so nothing on that PC's firewall has to change.

The third question is the surface, and it is genuinely separate. Press play in the desktop launcher and the sound comes out of that machine. Press the **same instrument** in a browser on your phone and it plays *there* — because the request carries which surface asked, not which machine executed. One line of IBL, no branch in the declaration that renders it. The same axis sends a download to the device in your hand while the work happened on the hub, and sends the clipboard the other way.

The seam also splits memory cleanly: your world-data (contacts, business, calendar, health) is shared and synced (CRDT union merge), while each body's subjective memory (conversations, deep memory, self-state) stays private.

### → Resident PCs, phone extensions, and media connections

A **resident PC helper** registered over USB stays connected after the USB drive is removed and starts at user login. The cockpit can update the helper and share the current Mac, Windows, or Linux desktop; the AI can address work to the registered PC by name. Minimal connectivity is separate from optional media installation, and long jobs return receipts for retrieving progress and results. A finished job is reported over the helper's own HTTP path the moment it completes, not on the next command poll. Updating a helper is one central deployment path whether you press the cockpit button or ask the AI (`[self:limb]{op:"update"}`): running jobs drain and desktop windows close before the install, the previous execution state is restored afterwards, and `[self:limb]{op:"list"}` reports whether each PC is on the current signed build (macOS helpers have been signed with the owner's certificate since 2026-10-25). → [Helper guide and OS requirements](helper/README.md)

When a registered PC reports a running IndieBiz OS, the hub sends a versioned IBL program through its helper and the PC executes it locally. The helper also handles file transfers and installation or startup of the remote body. [Remote PC execution](data/system_docs/remote_access.md)

An **Android phone** can also register over USB once and then connect remotely as an extension. The hub adds the IBL edition before sending a program to a registered phone or PC. On Android, the owner can also run shell or Python jobs if the app reports support, and grant read access to a document folder through the system picker. Standalone YouTube search and music playback paths run without a PC proxy; opening a YouTube video in an external app is distinct from confirming playback. Fixed control code already installed on the phone runs without spawning a separate Python process when its fingerprint matches, and results are pushed back over a reused connection; arbitrary code stays isolated (measured on one phone: the on-device part of a single control call went from about 2.6 s to under 0.1 s). → [Remote phones](data/guides/remote_phone.md) · [Standalone playback](data/guides/youtube_relay.md)

**Media sessions** connect accepted voice/video calls and registered devices' cameras, microphones, speakers, and playback through a shared session layer. The existing registered script `미디어세션` controls them. Phone video playback is successful only after the display and first frame are observed. Remaining device, external-network, TURN deployment, and long-duration acceptance checks are documented in the [media implementation status](docs/MEDIA_COMMUNICATION_DESIGN_2026_10_13.md).

With a configured Korean 070 line, you can ask the hub to call a domestic number, deliver a message, and bring back an answer. If a contact has several numbers, you choose one before dialing. Right before dialing, the call assistant picks the newest GPT-Live conversation model your OpenAI account can use, and a rejected model never causes the same call to be dialed again. The receipt tracks the call, and the report returns to the originating conversation even after you close it. [Outbound calling and setup](data/guides/outbound_call.md)

### → Shared control drivers for apps and AI

The PC and phone control apps use the same stored functions as the AI. The AI chooses the device and goal; the driver checks the target, executes the request, and reports what it could verify.

| Target | Control path | Scope |
| --- | --- | --- |
| Local or registered macOS/Windows PC | `PC제어` / `PC제어확인` | Audio, displays, power, apps, clipboard, network, and OS controls |
| Registered Android phone | `Android제어` / `Android제어확인` · `Android연속제어` | Settings, sensors, and accessibility UI; finding elements, waiting for conditions, and collecting lists inside an app; a 1–8 step sequence within one app; reviewed notification replies. UI needs a compatible APK and only reaches apps allowed in the phone's **AI control management** |
| Local macOS Safari / Chrome | `Safari제어` / `Chrome제어` scripts | Window and tab operations with a check against the observed revision |
| Registered Windows Chrome | `PC제어` `chrome_*` actions | Tabs in a dedicated CDP profile |
| Registered Samsung TV (network API, no helper) | `TV제어` script | Power, input, volume, apps, DLNA playback; the hub keeps the verified driver's connection open across calls |
| One registered ipTIME router (from a Mac on the same network) | `공유기제어` script · `공유기접속요약` | Status, connected devices, DHCP, Wi-Fi, port forwarding, and connection history; renaming, LED changes, and reboots are approved on the Mac |

Device introductions contain identity, environment, purpose, and a driver reference. The AI reads current state and installation details when needed. A selected control part can supply a short **call brief** tied to its guide's fingerprint; every device's detailed catalog is not added to every turn. Receipt, execution, and verified outcome are separate states. An uncertain result is checked through the original receipt rather than replayed automatically. A new app route for Android continuous control is used only after you review and approve the plan on the phone, and payment, sending, deletion, sign-in, and permission choices are never part of an automatic tap route. For notification replies the AI only prepares the text; a person on the phone checks the app, conversation, and body, then sends or declines. These drivers use existing IBL functions and scripts; browser DOM automation remains a separate capability. Supported operations and remaining device checks: [PC](data/guides/pc_control.md) · [Android](data/guides/android_control.md) · [Safari](data/guides/safari_control.md) · [Chrome](data/guides/chrome_control.md) · [Router](data/guides/iptime.md).

---

## The split mind — define the problem, then execute it

The role that frames a request and the role that acts on it have different jobs. The first decides what problem the user is asking to solve. The second chooses tools, tests an approach, and brings back what it found.

A lookup such as “Find these announcements and summarize them here” runs in the current **EXECUTE** session, even when it takes several searches. When results from one step determine the next, a **THINK** turn starts with consciousness framing the current request. It does this again for follow-up and scheduled THINK turns. A research conversation can still keep its plan and sources across turns.

During **deep execution**, the executor tests a required condition first when the result could change the approach. When several paths are open, it records what it observed, which path to try next, and what would change that choice. Consciousness uses those observations at the next checkpoint to continue, change direction, or finish. You can set a level, for example “Use level 3 deep execution.” A higher level widens what consciousness examines and the budget it may spend; it is not a number of checkpoints. Consciousness reviews when the first substantive result arrives or when evidence could change the choice, and it does not review again without new evidence, even if budget remains. THINK turns and deep research default to level 1; ordinary EXECUTE turns have no such review. [Deep-execution levels and budgets](docs/LIVE_EXECUTION_INPUT_DESIGN_2026_12_21.md#8-심층실행-레벨로-감독의-사고-깊이와-예산을-정한다)

At each fork, the executor adds what it saw, what it decided, and what it will do next to the turn's **problem-space chart** — a record of the path taken. When it gets stuck, it reads the chart to pick another way among the paths it closed or never tried. EXECUTE and THINK turns share the same chart, and the chart is kept as long as the run's episodic record. In the execution trace, click a step number to read the judgment made at that step. **Copy reply reference for this step**, paste it into the original conversation, and write your answer on the next line; the executor receives that step with your answer. A past step arrives only as the judgment made at the time; reading it does not grant permission to send anything now. [Problem-space chart](docs/PROBLEM_SPACE_CHART_REDESIGN_2026_11_26.md) · [Reply-reference trial](docs/experiments/chart_adoption_2026_12_01/README.md)

The executor checks its work before answering. Consciousness can select an **independent review** when you ask for one or when a costly mistake would be hard to spot, such as in a proposal you plan to submit against a specification. The reviewer compares your request and explicit corrections with the final answer and its deliverables once. It reads the extracted text of PDF and Word deliverables and, in the owner's turns, reports placed in the shared warehouse. If a file cannot be read, the reason is recorded. When you name a local document that defines the task, the reviewer can also read the copy captured when the request was framed. The episode records whether the review ran and whether the goal was achieved. [Final review](docs/FINAL_GOAL_RESULT_COMPARISON_2026_11_07.md)

If a tool fails, the executor keeps its receipt and can try another approach within the current run. A later successful lookup leaves the original failure visible until there is evidence that it was resolved. [Failure recovery](docs/FAILURE_RECOVERY_REPAIR_DESIGN_2026_11_04.md)

You can send a correction while work is running in the system AI, app-maker, or ordinary project chat. Codex and Claude Code versions with confirmed support receive it at once over the open connection, and API models receive it with their next request. Otherwise it arrives at the next tool-result or final-response boundary. A command that has already started cannot be recalled. In system AI and project agent chats, **voice conversation** also lets you give an instruction, ask about progress, and hear a summary. The full reply stays in the chat, and accepted work continues after you close the voice session. Choose the voice model under Settings → **Voice conversation**: OpenAI GPT-Live or Google Gemini Live; leave the model blank to use the newest conversation model your key can reach. On the desktop and the remote launcher, voice continues the conversation you already have open. The voice model receives the last few messages and the state of any running work; questions, requests, and instructions go to that conversation's agent from the first sentence, and you hear the gist of the result. The member chat window, remote launcher, desktop, and phone conversation mode share the same voice code. On all of them, if you re-say a name that was misheard while the request is still running, the running work is stopped and a new request goes in with only that phrase replaced. A phone connects with its own keys, so the PC can be off. [Chat steering](docs/LIVE_EXECUTION_INPUT_DESIGN_2026_12_21.md) · [Voice setup](data/system_docs/remote_access.md)

The cockpit’s **Save / Balance / Max** lever selects model tiers for classification, execution, consciousness, and supporting tasks such as evaluation. You can change gear without restarting. [Model settings](data/system_docs/technical.md)

---

## Memories that learn you — and your spaces

Several memories learn from you automatically and keep themselves clean:

- **Episodic memory** — a new request can bring back up to three related past requests. Open the episode to see what actually happened. If the detailed record has expired, the request summary remains available. When the run's path record (problem-space chart) survives, recall marks it, so a turn that continues the same work can start from where the last one got to and which paths it closed. [Episode search](data/guides/body.md)
- **Idioms (procedural)** — the one memory that does not accumulate on its own. A procedure that keeps recurring is registered by hand as a named function and called as `[fn:name]`; which names are always introduced in the prompt is a human choice. Successes and failures are counted per revision of the function. [Memory architecture](data/system_docs/memory.md)
- **Deep memory (relational)** — after the answer is delivered, a distillation pass selects durable preferences, decisions, and dates from your words. Recall shows relevant facts with the date they were last seen.
- **Foraging memory (spatial)** — remembers where material lives and how to interpret it: what a table row represents, a column’s units, or the conditions for joining two sources. Meanings stay attached to their file or location, with evidence and scope preserved in editable documents that can rebuild the database index. Recall returns the location’s memories and reports whether their source evidence changed, is missing, is unchanged within the checked scope, or remains unknown. Metadata checks do not certify identical content; an explicit content check compares the recorded scope. Facts about you belong in deep memory; the foraging browser searches without personalized memory. → [Memory contracts and limits](data/system_docs/memory.md#포식-의미와-관측-판본-2026-10-18)
- **Task memory** — facts confirmed while doing a job that a guide or driver covers, such as resale sourcing or controlling the devices and apps in your home, accumulate as a map and leaf notes in `data/task_memory/<task>/`. The guide points to that place; whoever does the work opens the map, reads the leaves it needs, and updates them. Nothing is injected automatically; the device list the AI receives points to a device's note when one exists. → [Task memory](data/system_docs/memory.md#업무-기억--가이드드라이버에-딸린-기억-2026-11-29)
- **Clue memory** — a ledger (`data/task_memory/단서/`) that links experience worth reusing in other work, gathered while one body helps its owner and members, by subject and condition. After research or reading, each point of the answer is checked against the passages actually read, and what the source said, a synthesized judgment with its grounds, and a hypothesis with its test are stored apart. It also learns from video transcripts, user corrections, scheduled and delegated work, and the problem-space chart of turns whose path branched. It records who had the experience separately from whom it applies to, flags contradictory results under the same condition for re-checking, and propagates a faulty source only to the judgments that used it. Learning never holds up the reply, and nothing is injected: the executor searches it by task wording when useful and reads the evidence and counterexamples. → [Clue memory](data/system_docs/memory.md#업무-사이에-이어지는-단서기억)

A periodic consolidation pass (part of the immune patrol below) merges near-duplicates, prunes stale entries, and resolves contradictions, so memory stays sharp instead of bloating. Long-term writes happen **after the final response is delivered**, in one pass that selects durable value from the user's original words and actual tool observations; saving nothing is a normal outcome. Foraging memory distinguishes source statements, user declarations, and AI interpretations; repeated wording alone adds no evidence. Distillation no longer pre-judges candidates by surface form (politeness, question form, conjunctions, length): the full original goes to the distiller with each unit's position and hash, and the distiller decides authorship, adoption and durability.

What the body knows is stored in **vocabulary** (how to do things) and **memory** (what is the case). The **prompt** (guides) carries neither's content — only the names of words it can call and a map of its memories. Reading the guide for a particular job repeats the same shape at a smaller scale, adding that job's words (registered scripts and idioms) and its task memory. The fourth part, which puts all of this to use, is the **system**: the IBL grammar that composes words into sentences, the consciousness and executor that frame and supervise a problem, and deep execution with its problem-space chart. The first three grow as you work; the system stays small because every job carries it. → [Organizing principle](data/system_docs/architecture.md#조직-원리--프롬프트어휘기억시스템)

---

## The system watches itself

- **World Pulse** — hourly: economy, weather, news (every 6h), user activity, system health.
- **Self-Check** — once a day, a deterministic sweep: static consistency, a currency probe over every action's fixture, and a set of golden pipelines (**no model calls** — the AI patrol it replaced was retired). On `/self-inspect`, the system AI retries failures to classify them transient vs reproducible and rate fix difficulty (easy / medium / hard).
- **Commit-time guards** — the checks that hold the vocabulary together (a three-way match between source, tool schema, and handler) were extended to the *seams* — the things that aren't actions: an auth gate that fails **closed** rather than open, a check that every publicly-exposed route really has its own gate (the oracle is the live route table, not a re-parsed list), a scan for blocking calls inside async code (this server calls itself often enough that a blocked loop is a self-deadlock), a Unix-only-import scan for Windows portability, and a **fresh-clone CI** — because `main` once passed only on the machine that wrote it. The scanner that used to grep commits for retired phrases was itself retired on 2026-10-25 (its registry is archived); the weekly guide-hygiene pass now measures guides only against the current vocabulary, paths, observations and budget, and a guide that still checks out skips the model call.
- **Capability history** — records first observation, implementation and dependency changes, verification, repairs, and execution separately for vocabulary, scripts, and stored functions. Verification is tied to current fingerprints and explicit evidence; an unknown creation date stays unknown. → [Body history guide](data/guides/body.md)
- **Rehearsals** — send the system AI or a project agent a rehearsal turn, kept separate from real use, and open a fresh rehearsal conversation that does not inherit earlier trials. You can run the same request with and without one memory block to compare them ([Hippocampus on vs off](docs/HIPPOCAMPUS_ABLATION_2026_11_29.md) was done this way). Finished rehearsal exchanges move to a store outside the project's conversation database, so an agent reading its conversation history directly does not mistake them for real conversations. → [Rehearsal API](data/system_docs/technical.md)
- **Boot observability** — the subsystems a server may start without are wrapped in "log it and carry on" blocks, which is correct; the problem is that three days later the answer to "why did nothing get scheduled?" is somewhere off the top of a terminal. Every one of those blocks is now instrumented, and a failed boot step shows up in the health endpoint.
- **Self-repair** — When the owner directly requests a program change, the agent edits and tests the source checkout in the same turn. File tools are the only way to make the change: on macOS, the kernel refuses writes to program sources from shells and scripts an agent starts. File-tool changes are recorded, so stopping the turn before the change is confirmed reverts them. Scheduled and delegated tasks can propose changes. The running backend uses a sealed copy of the code. Once the agent confirms a tested change to that code with `[self:patch]{op:"apply"}`, the original conversation receives the outcome of the worker replacement after the turn ends. A follow-up turn can verify the live behavior. [Self-repair design](docs/SELF_REPAIR_ONE_PATH_DESIGN_2026_12_03.md)
- **Prompt composition** — the system runs many kinds of LLM agent (system AI, project agents, consciousness and its supervisor, the unconscious classifier, the evaluator, the memory distiller, the IBL translator …) and each assembles its prompt differently. A **Prompt composition** window in the launcher's glasses (logo) menu shows, per agent, the assembly as layers — system prompt / turn context / user message — piece by piece with source, condition and size; the variable pieces (associative memory, IBL environment, project memory, world state) are produced by running the real builders on one sample message, so the sizes are actual (embedding search only, no model call). Its sibling **Guide files** window lists every guide in `data/guides/` with its registration, freshness and budget marks, and lets you read and edit them in place.

---

## Agents you design, teams that delegate

You don't just say "act as a doctor" — you define **who** an agent is and **how** it communicates, and it remembers *your* context (medications, preferences, past conversations):

```yaml
agents:
  dr_kim:
    role: |
      You are Dr. Kim, an internal-medicine specialist of 20 years.
      You acknowledge the patient's concern before asking questions,
      explain terms in everyday language, and always end with clear next steps.
    allowed_nodes: [sense, self, limbs, others, engines]
```

You define *who* an agent is, not *which model* runs it — model and API key are decided centrally by the gear lever above (with an optional per-agent **pin** to override one agent's tier). Agents form teams and delegate — synchronously (`call_agent`, wait for the result), on a schedule (hand a task to another agent's clock), or via a written plan (`create_plan` → `execute_plan`, each agent runs its part and hands off). Agents with a communication channel (Nostr, Gmail) can take orders remotely and reach other people's agents over **IndieNet** (Nostr; DMs use modern NIP-17 gift-wrap encryption).

Delegation also has a **task-scoped** form (`[others:delegate]{scope:"task", request_id:…}`): each call opens an independent session under the current conversation's parent task, several run side by side with `&`, the parent waits for its own children even when its model answered first, a follow-up continues a worker by its `worker_ref`, and the parent can steer a running child (`[self:task]{op:"steer"}`) without that counting as a user instruction. A delegated *fixed* IBL workflow is executed as written — original text, edition and inputs — rather than re-interpreted by the receiving model. Coding tasks handed to an external repository are checked in an isolated copy, and only one candidate is conditionally merged back. None of this added a node or an action.

Other people's AIs can be contacts too. The **AI agent directory** app (registered script `AI에이전트목록`) keeps external AIs in a private ledger separate from neighbor permissions and records, per task, how they compared with handling it yourself and the verdict (advantage confirmed, no advantage, undecided). For a peer with a public A2A card, a text request carrying only public or synthetic material goes through preview → explicit permission → send → retrieval by request key; web chat AIs (에이닷올, 이음큐브) are asked through verified dedicated drivers. The only grounds for choosing an external AI is an advantage confirmed for that task (success on other tasks or response counts do not count), and comparison verdicts are kept as owner-only clues. [External AI contacts](data/guides/external_ai_agents.md) · [Communication channels](data/system_docs/communication.md#외부-ai-연락처--업무별-비교와-a2a-의뢰-2026-12-14)

---

**The IBL dictionary** opens from the conversation header: a separate window in Electron and a dialog on the web. Selecting an action attaches it to the next message in the originating conversation. **My vocabulary** manages which bundles you own and activate. YouTube and CCTV collect their operations under `limbs:youtube` and `limbs:cctv`; effects and execution location are declared per operation.

## Under the hood (reference)

<!-- IBL_STATS:START -->
**6 nodes, 149 composable actions** — one tool (`execute_ibl`), one vocabulary, not 149 schemas:

| Node | Actions | What lives here |
|------|---------|-----------------|
| **sense** | 37 | Retrieval — web/news search (one verb, `source`-branched), any RSS/Atom feed, finance, real estate (official prices + live listings), accommodation, second-hand markets, freelance marketplaces, legal, statistics, classic literature, performances, academic papers/dissertations/researchers, entity resolution (Wikidata), AI startup grants — plus the *indexical* senses each body answers its own way (notifications, location, mic, camera; no hardware → an honest `no_hardware`, never a guess) |
| **self** | 55 | System management, workflows, triggers, goals, files (read/write/edit/fill, plus surgical edits to a live spreadsheet), deep + forager memory, **ledgers** (business catalog, personal/company finance, health records), grounded Q&A over your own document piles, registered scripts, USB-limb issuance, the web-app registry, slides & decks, library install (approval-gated) |
| **limbs** | 11 | UI automation (browser, Android, desktop screen), phone-native actions, a guest PC reached by USB limb, media playback (YouTube), window opening, maps |
| **others** | 16 | Collaboration, delegation, **asking another body in plain language**, messaging (DM/feed/board/Nostr NIP-17), neighbor CRM (contacts are ops on a neighbor — a warehouse address is just another contact type), auto-response and publishing |
| **engines** | 5 | Pure media generation — images (generate + vision read/critique), icons, websites. Slides and video moved to `self` in the 2026-08 consolidation |
| **table** | 25 | Currency algebra — transformers (filter/sort/take/select/dedup/groupby/join/union/merge/rename/flatten), the higher-order **`each`**, and emitters (chart/spreadsheet/document/structure). Split out of `engines` so the grammar survives even when heavy media generation is off |

IBL's definition lives in a single source of truth (`data/ibl_nodes_src/` plus each package’s `ibl_actions.yaml`, built to `data/ibl_nodes.yaml` via `scripts/build_ibl_nodes.py`), and a commit-time check matches source ↔ tool schema ↔ handler three ways. Tool **packages** (45 in the held catalog, plus 5 backend core modules; activation is per body) are folders — drop one in and it's recognized, independent of the language; an AI agent can build, install, or modify them for you. Per-agent `allowed_nodes` restricts what each agent can reach.
<!-- IBL_STATS:END -->
(The numbers in this section are regenerated from the registry by `scripts/build_ibl_nodes.py` — don't edit them by hand.)

---

## Getting started (recommended)

The easiest way to install IndieBiz OS is through **Claude Desktop**.

1. Open **Claude Desktop** and switch to the **Claude Code** tab.
2. Tell Claude:

```
"Install IndieBiz OS from https://github.com/kangkukjin/indiebizOS on my PC"
```

3. Claude clones the repo, installs dependencies (Python, Node.js), asks about your needs, and sets up a system tailored to you.

> **Why Claude Desktop?** IndieBiz OS is a living system, not a static `npm install`. The agent that installs it becomes the blacksmith who keeps forging it to fit you.

**You'll provide:** an LLM API key (Anthropic, Google, or OpenAI) — or a Claude Code / Codex subscription login, which needs no key; answers to a few questions about what you want; external API keys only as you actually use those features. To also turn on the public surfaces — Shared Warehouse, remote access — you'll additionally need a **Cloudflare account + your own domain**; the full setup map is in the [Getting Started guide](GUIDE_EN.md#1-getting-started).

<details>
<summary><strong>Alternative: download the desktop app (no Claude Desktop)</strong></summary>

Don't have Claude Desktop? Download a prebuilt desktop app. It bundles everything (Python, Node, all runtimes) inside the app, so nothing has to be installed on your machine and installing costs nothing — you just enter your own AI API key (Anthropic / Google / OpenAI) on first launch.

Get it from the [**app-latest** release](https://github.com/kangkukjin/indiebizOS/releases/tag/app-latest):
- **macOS (Apple Silicon)**: `IndieBiz-*-arm64.dmg`
- **macOS (Intel)**: `IndieBiz-*-x64.dmg`
- **Windows**: `IndieBiz-Setup-*.exe`

Open the `.dmg` and drag IndieBiz into Applications (macOS), or run the installer (Windows). The apps aren't code-signed yet, so the first launch may need **right-click → Open** on macOS, or **More info → Run anyway** on Windows SmartScreen.

**Language:** the AI replies in whatever language you write to it, so no setting is needed. The interface language is chosen in the launcher (한국어 · English · 日本語). Korean is the source and the others are **generated at build time** and shown offline — interface text is never sent anywhere for translation at runtime, and your conversations, file names and inputs are not translated at all. Adding a language requires registering it in `frontend/i18n/languages.json`, filling the translation memory, and building the interface. (The bundled guide documents are currently Korean.)

</details>

<details>
<summary><strong>The canonical path: source install (macOS · Windows · Linux)</strong></summary>

This is the **canonical install path** — CI verifies this exact recipe on all three OSes on every push (clone → bootstrap → boot → `/health` 200). The Claude Desktop path and the desktop app are both wrappers around it.

```bash
git clone https://github.com/kangkukjin/indiebizOS.git
cd indiebizOS
python3 scripts/bootstrap.py     # Windows: py scripts\bootstrap.py
python3 scripts/update.py        # upgrade later (keeps your package on/off choices across git pull)
```

The bootstrap creates `.venv` (auto-selecting Python 3.10–3.13), installs backend dependencies (core strictly; tools and semantic-memory extras best-effort — without the latter, recall degrades to keyword search), seeds `.env` from `.env.example` (put your LLM API key there), and installs the Electron desktop UI if `npm` is present — backend-only otherwise (remote launcher/REST still work).

Optional dependency: **LibreOffice** — needed only for ledger (xlsx) rendering with formula recalculation (`[engines:render]{op:"xlsx"}`): macOS `brew install --cask libreoffice` / Linux `apt install libreoffice-calc` / Windows official installer. Without it, only that feature fails — honestly, with the install hint.

Run:
```bash
./start.sh                              # macOS/Linux (backend + desktop UI)
```
Windows: `.venv\Scripts\python.exe backend\api.py`

You configure agents, packages, and preferences yourself on this path. The Claude Desktop path is more comfortable because the AI handles all of it for you.
</details>

---

## What's core vs what's yours

The base edition includes the IBL grammar and runtime, the launcher, and a set of vocabulary bundles and apps. Open **My vocabulary** from the launcher’s glasses menu to choose the bundles you want on this device.

- **To pause a bundle**, move an optional bundle to the vault. Its files and settings stay on the device. Move it back to the desktop when you want the AI to use its words again.
- **To add a part**, move a bundle from the shelf to the desktop to install it. If someone sends you an `.iblpack` file, import it from the vault. File imports arrive asleep, ready for you to enable.
- **To remove an installed part**, right-click its bundle and choose the removal option. You can review which apps or scheduled tasks depend on it before confirming. Data created while using the part stays on this device.

In a source install, base bundles live in `data/packages/installed/`, shelf originals in `data/packages/not_installed/`, and parts you install in `data/parts/`. Your activation choices are stored separately in `data/vocabulary/activation.json` across base-edition updates. [Package management](data/system_docs/packages.md#기본판과-몸에-들인-부품) · [Bundle file format](docs/IBLPACK_FORMAT.md)

---

## Technical Stack

- **Backend**: Python FastAPI (port 8765)
- **Frontend**: Electron + React (TypeScript)
- **AI providers** include Anthropic, Google, OpenAI, DeepSeek, EXAONE, OpenRouter, local Ollama models, and the Claude Code and Codex subscription CLIs. For Codex, choose a version to pin it or a family such as `astra` or `sol` to follow the installed catalog’s preferred model in that family. [Provider settings](data/system_docs/technical.md)
- **Database**: SQLite
- **Document engines (optional)**: ONLYOFFICE Docs (a local container, published on this PC's loopback only) for original-format office documents and spreadsheets · RHWP for HWP/HWPX · Tesseract for OCR. The system starts without them; only those editing features are off.
- **Deployment**: Local-first, optional Cloudflare Tunnel for remote access

---

## Running

```bash
# Development mode
./start.sh

# Or separately
.venv/bin/python3 backend/api.py     # Backend from the repository root (port 8765)
# In another terminal, from the repository root:
cd frontend && npm run electron:dev  # Frontend (Electron)
```

`start.sh` runs the backend through the repo's `.venv` only (create it with `python3 scripts/bootstrap.py`; there is no silent fallback to system Python). `backend/api.py` is the restart controller: `start` is the default action, and `status` / `restart --wait` / `shutdown --wait` are the operating verbs.

---

## Change history

The running record is `git log` and [`data/system_docs/changelog.log`](data/system_docs/changelog.log). The long documentation-update digests this README used to carry (2026-06 → 2026-10) are archived in [docs/README_CHANGE_HISTORY.md](docs/README_CHANGE_HISTORY.md).

*IndieBiz OS — An AI system that grows with you, not one that's given to you.*
