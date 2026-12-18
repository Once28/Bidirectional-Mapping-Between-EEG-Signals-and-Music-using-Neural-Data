# Vocabulary

Precise words for qualities a product should have. Lauren Tan's point in [learn new words](https://x.com/poteto/status/2128224903812006072) is that you can only ask for what you can imagine. The terms below are the web- and software-relevant ones from Ziwen Xu's [game-dev vocabulary](https://x.com/ziwenxu_/status/2129076297951322265), which built on that post. Rendering, lighting, materials, nature, audio and game-feel physics are left out.

Use a term when a request is vague ("make it snappy", "make it solid", "make sure it's fair"). Open this file, pick the word, and ask for that. Do not load it by default.

## Responsiveness

- **Perceived latency:** how slow the interface feels, not the measured round trip. Ask for it when the work is done but the screen still feels stuck.
- **Optimistic UI:** show the result the user intended before the server confirms, then correct it if the request fails. Ask for it when a tap waits on the network before anything moves.
- **Graceful degradation:** keep the important action possible when a capability is missing. Ask for it when a feature depends on a browser API, a network, or a permission that may not be there.
- **Progressive enhancement:** start from a working core, then add richer behaviour on top. Ask for it when the page is a blank shell without JavaScript, or a feature only exists in the enhanced path.
- **Skeleton screens:** a loading state that keeps the layout of the settled page, with content replaced by bones of the same boxes. Ask for it when a spinner or a shorter stack of bars makes the page jump on arrival.
- **Instant feedback:** a visible or haptic reaction in the same frame as the input. Ask for it when a press, toggle or drag does nothing until a request returns.
- **Debounce and throttle:** debounce waits until input pauses before running; throttle runs at a fixed pace while input continues. Ask for it when search, resize or scroll handlers fire work on every event.
- **Prefetching:** load the next likely page or data before the user asks. Ask for it when the obvious next step is a cold wait you could have started earlier.
- **Loading masking:** hide a load behind a transition that already had a reason to exist, such as a fade or a panel sliding in. Ask for it when an unavoidable wait is shown as a raw spinner.

## Interface

- **Progressive disclosure:** show the essentials first, and reveal detail as it is needed. Ask for it when a screen presents every option, field or advanced control at once.
- **Information scent:** cues that tell someone they are on the path to what they want. Ask for it when a label, nav item or search result looks relevant but leads somewhere else, or hides the right path.
- **Visual hierarchy:** the most important thing is the most prominent. Ask for it when a first glance cannot tell what the page is or what to do.
- **Gestalt principles:** people group things by proximity, similarity, continuity and enclosure. Ask for it when related items feel scattered, or unrelated items read as one group.
- **Fitts's law:** a target is faster to hit when it is larger and closer. Ask for it when a frequent or primary action is a small or distant control, especially on a phone.
- **Hick's law:** choosing takes longer as options increase. Ask for it when a decision is delayed by a long list of similar actions with no default.
- **Recognition over recall:** it is easier to recognise a choice than to remember a name or command. Ask for it when a task depends on remembering a label, shortcut or path instead of picking from what is on screen.
- **Consistency:** the same thing looks and behaves the same way across the product. Ask for it when a pattern already exists and a new screen invents another.
- **Mental model:** the user's picture of how the system works. Ask for it when the UI contradicts what someone would reasonably assume, or uses a metaphor the product does not keep.
- **Wayfinding:** cues that answer "where am I, what can I do, how do I get back". Ask for it when someone is lost inside a flow, a settings tree or a multi-step task.
- **Contextual prompts:** a hint or action that appears in the moment it is useful. Ask for it when help lives in a distant doc, or a tip interrupts work that did not need it.
- **Focus states:** a clear, visible sign of the keyboard or pointer's current target. Ask for it when a form or toolbar cannot be used from the keyboard, or the focused control is invisible.
- **Legibility:** text can be read at the size, contrast and distance it will be seen. Ask for it when body copy, labels or numbers fail contrast, wrap badly or shrink on a phone.
- **Safe area:** content and controls stay inside the display region that is not covered by a notch, home indicator or rounded corner. Ask for it when a phone layout tucks actions under system chrome.
- **Accessibility:** people can perceive, operate and understand the interface with the assistive tools they use. Ask for it when a flow depends on colour alone, has no names for controls, ignores the keyboard, or fights reduced motion or zoom.
- **Localization:** the product fits another language and region: copy, typography, numbers, dates, currency and layout direction. Ask for it when a translation will be added, or when English-length copy and date formats are assumed.
- **Onboarding and FTUE:** the first-time path that teaches the product by use, not by a tour that blocks it. Ask for it when a new user meets a blank surface, a long slideshow, or a feature they cannot find again later.
- **Affordance:** the object suggests how it can be used. Ask for it when a control does not look operable, or a static element looks like a button.
- **Signifiers:** the visible cues that point to an affordance, such as a label, a handle or a focus ring. Ask for it when the action exists but nothing marks it.
- **Teach by doing:** the first use is a real task with guidance, not a separate tutorial. Ask for it when onboarding is a carousel of screens, or the first useful action is postponed until "you can skip this".
- **Discoverability:** a capable user can find the action without being told it exists. Ask for it when a feature is buried, unnamed, or only reachable from a command someone would not think to search for.
- **Golden path:** the main successful journey, kept short and obvious. Ask for it when the happy path is slowed by optional branches, warnings or setup that most people do not need.
- **Breadcrumbing:** a trail of small cues that leads someone through a longer path. Ask for it when a multi-step task drops people without a next action, or hides how far they have come.

## Systems correctness

- **Liveness:** a requested action is guaranteed to finish eventually. Ask for it when a queue, lock, retry or handshake can wait forever.
- **Deadlock freedom:** two or more waiters cannot block each other permanently. Ask for it when work takes more than one lock, slot or resource at a time.
- **Livelock:** work keeps running but makes no progress. Ask for it when retries, redirects or conflict loops spin without ending.
- **Starvation:** one waiter never gets a turn because others are always served first. Ask for it when a fair queue, scheduler or rate limit might postpone some work indefinitely.
- **Race conditions:** the result depends on the unpredictable order of concurrent events. Ask for it when two requests, tabs or jobs can touch the same state at once.
- **Linearizability:** a concurrent operation looks as if it happened at a single instant, in an order consistent with real time. Ask for it when two clients must agree on "what is the current value" after overlapping writes.
- **Serializability:** a group of transactions has the same result as running them one at a time. Ask for it when multi-step updates must not interleave into a state that no serial order would produce.
- **Eventual consistency:** replicas may differ briefly, and are guaranteed to agree later if updates stop. Ask for it when the UI or a cache may show a stale value, and you need to say for how long and how it converges.
- **Idempotency:** doing the same request twice has the same effect as doing it once. Ask for it when a retry, a double click or a webhook may fire again.
- **Atomicity:** a group of changes all happen, or none of them do. Ask for it when a failure mid-update can leave a half-written record.
- **Determinism:** the same inputs produce the same outputs. Ask for it when a test, a migration or a replay must not depend on time, randomness or iteration order.
- **Invariants:** statements that must always be true, or the program is wrong. Ask for it when the code assumes a rule it never checks, such as a balance that cannot go negative.
- **Vacuously true:** a claim holds only because it was never tested, such as "every item satisfies X" when the list is empty. Ask for it when a test or an invariant passes on no data, or a filter makes the assertion empty.
- **Fuzzing:** throw generated, unexpected inputs at an interface and watch for crashes or broken rules. Ask for it when parsers, decoders or validators have only been tried with polite examples.
- **Property-based testing:** state a rule that should always hold, and let a generator search for a counterexample. Ask for it when a few example tests cannot cover the space of inputs.
- **Golden and snapshot tests:** compare today's output with a stored, reviewed original. Ask for it when a rewrite, a render or a serialised fixture must not change silently.
- **Regression gates:** checks that must stay green, so a fixed bug or a measured budget cannot slip back. Ask for it when a fix has no test, or a performance limit is only watched by hand.
- **Client-side prediction:** apply the user's action locally before the server confirms it. Ask for it when a collaborative or live view waits on the round trip before the person sees their own change.
- **Server reconciliation:** correct the client's predicted state when the authoritative result arrives. Ask for it when prediction is in use, and you need to handle rejection, reordering or a conflicting write.
- **Clock sync:** agree a time base across machines, and do not assume one clock is truth. Ask for it when ordering, expiry, or "who happened first" depends on timestamps from more than one device.

## Performance

- **Frame budget:** the time a frame may take and still hold the target rate, 16.7 ms at 60 fps. Ask for it when a click, scroll or animation misses frames on a mid-range phone.
- **Frame pacing:** frames arrive at an even interval, not in bursts. Ask for it when the average rate looks fine but motion still stutters.
- **Percentile and p99 latency:** the slow tail of a distribution, not the average. Ask for it when a mean looks healthy but some users or some frames are much worse.
- **Hitches:** short freezes in an otherwise steady interaction. Ask for it when scrolling, typing or an animation pauses for a beat, even if the overall rate is high.
- **CPU-bound vs I/O-bound:** the wait is in computation, or in network, disk or another service. Ask for it when you are about to "make it faster" without knowing which kind of wait it is.
- **Time slicing:** break a long task into chunks so the UI can paint and take input between them. Ask for it when a large render, parse or filter locks the main thread.
- **Memory pools:** reuse a fixed set of buffers instead of allocating on every turn. Ask for it when a hot path on the client allocates so often that it hitches on garbage collection, or a server request path does the same under load.
- **Profiling:** measure where time and memory actually go, then change that. Ask for it when a performance fix is based on a guess, or a single best-case run.

## Production

- **Kill switches and feature flags:** turn a behaviour on or off without a deploy, including an emergency off. Ask for it when a risky change is heading to production with no way to disable it quickly.
- **A/B captures:** record the same state under two variants so you can compare them. Ask for it when an experiment will be judged from memory or from a single screenshot.
- **Blind review:** a reviewer judges the work without knowing which variant or author it is. Ask for it when a visual or copy choice should not be biased by who made it, or by which one is "ours".
- **Reference matching:** compare the result to an agreed visual or behavioural target, not to taste in the moment. Ask for it when a design or a migration is supposed to match a screenshot, a recording or a previous release.
- **Telemetry and heatmaps:** recorded use, including where people click and where they stop. Ask for it when a decision about a flow is being made without evidence of what people actually do.
- **Playtesting and user testing:** watch a real person attempt the task. Ask for it when the team can only guess where a new flow will confuse someone.
- **Crash reporting:** collect crashes with enough context to reproduce them. Ask for it when a failure in production leaves only a user report, or a log line with no stack.
- **Bisecting regressions:** find the commit that introduced a break by narrowing the history. Ask for it when a bug "appeared recently" and the suspect list is the whole log.
- **Visual regression testing:** automatically compare screenshots or renders to a baseline and fail on unexpected diffs. Ask for it when a CSS or component change can break a page that nobody will open by hand.
