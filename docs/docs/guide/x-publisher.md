---
id: x-publisher
title: X publisher (official API)
sidebar_label: X publisher
description: Post to X and use the rest of X's API through the official API v2 -- X Studio, every operation of X's own spec, media, Sign in with X, vaulted keys and an approval card for every action.
---

> This page is published at [kazma.ai/docs/x-publisher/](https://kazma.ai/docs/x-publisher/) ([Arabic](https://kazma.ai/ar/docs/x-publisher/)).

Kazma tweets **only** through the [official X API v2](https://docs.x.com/x-api/posts/manage-tweets/introduction) using **OAuth 1.0a user context**. There is no scrape path, no Playwright/computer-use poster, and no app-only Bearer posting. Beyond posting, every other operation of X's API -- likes, follows, lists, bookmarks, direct messages, Spaces, search, streams and the rest -- is reachable through the official API too ([The whole X API](#the-whole-x-api)), with the app's Bearer token or Sign in with X (OAuth 2.0) where an operation needs them.

## Posting fresh Kazma repository metrics

Ask Kazma to call **`repository_metrics`** before drafting a metrics post.
The read-only tool measures its own source installation with the official
generator and returns the commit, timestamp and fresh file, line, package,
test-file, test-function and commit counts. It ignores cached `METRICS.md`
figures, reports tracked changes, and refuses a measurement if the source
changes while it runs. A wheel installation without the source checkout
reports that measurements are unavailable.

The tool does not import tests or run pytest on the live server. It returns
**`collected_tests`**, including parameterized cases, from a collection receipt
produced by a successful trusted development/CI run. The receipt must match a
SHA-256 fingerprint of the tracked source, tests, fixtures and collection
configuration. Merge-only commits and checkout line endings do not invalidate
it. The result reports the collecting environment and time.

Use the verified collected count for the test headline. **Test functions are
source definitions, not the headline test count; collected cases are not tests
passed.** A missing or stale receipt means omit the test count, not replace it
with function definitions. To refresh it in the development checkout, stage
new source/test files, run `python scripts/generate_metrics.py --write --require-collected`,
and commit its outputs. A pre-commit/CI gate rejects a stale shipped receipt.
Do not enable a general shell interpreter to refresh metrics. Posting still
requires the normal X approval.

## What is official

| You do | Kazma does |
|--------|------------|
| X Developer account + Project + App | Nothing until keys exist |
| App **User authentication = Read and write** | Refuses 403 with that hint |
| Generate the **four** OAuth 1.0a values | Stores them in the vault via **Settings → X** |
| Label the account [Automated](https://help.x.com/en/using-x/automated-account-labels) | Reminds you; cannot set the label via API |
| Approve outbound tweets | Chat tools always ask. Web confirmation applies when you can approve your own actions. With delegated approvers, use the chat approval card. |

Do **not** paste keys in chat. `vault_store` would put them in history. Settings → X writes `connectors.x.*` through ConfigStore, which vault-encrypts `api_key` / `*_secret` / `access_token`.

## Two surfaces

| Surface | Path | What it is |
|---------|------|------------|
| **X Studio** | `/x` | First-class composer + X-only planner. Post now, schedule, reschedule, thread hops, delete a live tweet, load a saved draft. |
| **Scheduled** | `/scheduled` | Mixed clock: cron jobs **and** X posts. X Studio's **All clocks** button opens this page on purpose. |
| **Chat tools** | Telegram / Discord / Slack / Web chat | `x_post` / `x_schedule_post` / `x_delete_post` / `x_cancel_scheduled_post` — always HITL, even under YOLO. |

Settings → X holds credentials, caps, independent X model bindings and reply
subject policies. Compose, review and plan on `/x`.

## Setup

1. [developer.x.com](https://developer.x.com) → create the application available to your account.
2. User authentication settings → **Read and write**.
3. Keys and tokens → API Key, API Key Secret, Access Token, Access Token Secret.
4. Kazma **Settings → X** → paste the four values + your `@handle` → Save → Test (`GET /2/users/me`).
5. Enable posting. Open **X Studio** (`/x`) to write and schedule.

Test proves the authenticated account's identity. It does not prove write,
mentions-read, media-upload or analytics access; confirm those capabilities in
the developer console. Endpoint denials remain typed rejected outcomes.

Under **Settings → X → Limits**, select the active reply job. Each job
remembers its own maximum permission for this verified account. Start with
**Drafts only**. To consider automatic replies, review and save the job in
draft or off mode, evaluate the saved configuration, then activate separately.
All subject, consent, account permission and release checks still apply.
Switching a job invalidates the previous evaluation. Existing installations
use their previous controls until a job is saved. If the account changes
after setup, automation stays held until the job is reviewed again.

من **الإعدادات ← إكس ← الحدود** حدّد مهمة الردّ النشطة. يحفظ كل خيار
الحدّ الأقصى لصلاحيته للحساب الموثّق. ابدأ بالمسودات فقط. للرد التلقائي
راجع المهمة واحفظها في وضع المسودات أو الإيقاف، ثم قيّم الإعدادات المحفوظة
وفعّل الردّ بشكل مستقل. تبقى شروط الموضوع وموافقة المتلقّي وإذن الحساب
والتقييم سارية. تغيير المهمة يُبطل التقييم السابق. عند تغيير الحساب بعد
الإعداد تتوقّف الأتمتة حتى تراجع المهمة مجددًا.

Optional env (overrides ConfigStore when set): `X_API_KEY`, `X_API_KEY_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`. Kill-switches: **`KAZMA_X_POST=0`** (all posting), **`KAZMA_X_SCHEDULE=0`** (scheduling only).

Under **Voice**, combine language, length and formality in one request.
Try “Please reply in Kuwaiti Arabic and keep it short” or “English,
بجملتين، بدون عامية”. Check the proposed fields before applying. The editor
matches a limited vocabulary locally. Conflicting or unrecognized clauses
leave the form unchanged. This control cannot change publishing authority.

في **الأسلوب** اجمع اللغة والطول ودرجة الرسمية، مثل «رد بالعربي
والإنجليزي واختصر». راجع التعديلات قبل تطبيقها. يتعرّف المحرّر محليًا
على عبارات محددة، ولا يغيّر الإعدادات إذا تعارضت التعليمات أو لم يفهمها
بالكامل. ولا يمكن لهذا الحقل تغيير صلاحيات النشر.

## X Studio (`/x`)

X Agent opens **Today** at `/x`. The daily briefing counts the last 24 hours of local activity in this space, outstanding reviews, overdue cases, uncertain sends and upcoming bookings. It groups unanswered questions by subject. It does not fetch X or run a model. **Review inbox** opens pending conversations.

Use **Studio** for drafts and threads, **Calendar** for scheduled posts, **Agent** for settings and evaluation, **Insights** for health and **Activity** for individual operations. Existing links to `?tab=threads`, `?tab=conversations` and `?tab=datasets` still open the corresponding workspace.

The posting dialog uses the account ID and username returned by X. The
visibility shown is the last verification result. A cached poll never renews
that result. Use **Test** after changing a handle or account visibility.

تعرض نافذة النشر معرّف الحساب واسم المستخدم من إكس والجمهور عند آخر تحقق.
استخدم **اختبار** بعد تغيير اسم المستخدم أو خصوصية الحساب.

**Insights** counts review events over 24 hours. Reply latency runs from the
local mention claim to its posted status. Usage sums the latest decision on
each visible mention received in the window. Earlier retries, standalone
previews and X fees are outside this figure. Unpriced calls are counted
separately. With no known prices the dollar amount is unavailable.

In **Agent → Testing**, open a recorded held-out candidate in a release
collection. Optionally rate factual support, language and tone together.
Give facts a separate “No factual claims” rating where appropriate. Complete
the human attestation. Imports and edits reset the ratings. Inspect the
results by language in the collection or in **Insights** for a current
qualified report. Grades are optional and coverage is shown. A failed grade
on a predicted automatic reply blocks qualification. No rating is inferred
from post counts, operator approvals or model judgments.

في **الوكيل ← الاختبارات** افتح مسودة مسجّلة من حالات الاختبار المستقلة
وقيّم التوثيق واللغة والأسلوب معًا إن رغبت. اختر «لا توجد ادعاءات واقعية»
عند انطباقها ثم أكّد المراجعة البشرية. يلغي التعديل والاستيراد الدرجات
السابقة. راجع النتائج حسب اللغة في المجموعة أو في الإحصاءات للتقييم الساري.
إخفاق ردّ مرشّح للإرسال الآلي في أي معيار يمنع التأهيل.

**Insights → Read counts from X** is optional. Confirm to request up to
ten recent published posts and replies from this Space in one budgeted read.
Deleted posts, imported history and reposts are excluded. Only unique results
whose author matches the verified account are displayed. A dash means the
count was unavailable. Coverage and measurement time accompany every result.
These public counts do not prove access to private analytics or answer quality.

في **الإحصاءات ← قراءة الأرقام من إكس** أكّد الطلب لجلب أرقام آخر عشرة
منشورات وردود من هذه المساحة بقراءة واحدة. تُستبعد المنشورات المحذوفة
والمستوردة وإعادات النشر. تظهر فقط النتائج الفريدة المطابقة للحساب
الموثّق مع وقت القياس ونطاقه. تعني الشرطة أن الرقم غير متاح.
لا تثبت الأرقام العامة جودة الرد أو صلاحية الاطّلاع على التحليلات الخاصة.

Daily chat delivery is off by default. In the owner's space an administrator
can set a time under **Publishing controls**. This approves sending counts
only to the owner's configured operations channels in the selected time zone.
Clear the time to turn it off. The X scheduler has a 15-minute delivery
window. There is no catch-up or automatic repeat after an uncertain result.
Other spaces keep their briefings on Today.

الإرسال اليومي متوقف مبدئيًا. يمكن للمسؤول في مساحة المالك تحديد وقت من ضوابط
النشر للموافقة على إرسال الأعداد فقط إلى قنوات التشغيل المضبوطة للمالك. امسح
الوقت للإيقاف. لا يُعاد الإرسال عند عدم التأكد، ولا تُرسل بيانات المساحات الأخرى.

تعرض **المؤشرات** أحداث المراجعة خلال يوم، ومتوسط الوقت من تسجيل الإشارة
إلى نشر الرد. تشمل التكلفة المعروفة آخر قرار لكل إشارة ظاهرة وردت خلال اليوم،
وتُعرض الطلبات غير المسعّرة منفصلة. لا يشمل المبلغ المعاينات أو رسوم إكس.

افتح **الوارد** للمراجعة و**الاستوديو** للمسودات والسلاسل و**التقويم** لمتابعة المنشورات المجدولة. تجد إعدادات الوكيل وتقييمه في **الوكيل** وصحة التشغيل في **المؤشرات** وتفاصيل العمليات في **النشاط**.

يفتح وكيل إكس على موجز اليوم. يعرض النشاط المحلي لآخر 24 ساعة والحالات المفتوحة والمنشورات القادمة. تفتح مراجعة الوارد المحادثات المعلّقة، ويحتوي الاستوديو على محرّر المنشورات.

**Composer**

- Live ToU preview from `evaluate_post` (280 chars, or up to 25,000 with X Premium; `@` / `#` / `$` caps) — no network, no ledger write (`POST /api/x/preview`).
- **Post now** → `publish_x_post` (`POST /api/x/post`). The same approval rule applies to uploading, booking, moving a scheduled post, approving a reply, publishing a thread and deleting on X.
  إذا حُدّد لك معتمِدون فلا تكفي نقرتك للنشر أو الرفع أو الجدولة أو الحذف على إكس. اطلب الإجراء في المحادثة ليُراجعوا بطاقة الموافقة.
- **Schedule** → `book_x_post` (`POST /api/scheduled/x`). Caps and the 30-day duplicate hash are reserved at booking.
- **Generate drafts with X model** → `draft_posts` (`POST /api/x/generate`): one to three alternatives from your brief, each fact-checked, saved to **Drafts**; nothing is sent to X.
- **Reference documents** (Settings → X, `connectors.x.drafting.reference_files`): up to three text files, one path per line, relative to the active workspace or absolute. Generate reads them whole every time, so an edited file is used at the next draft. The drafter gets them as the facts its posts may state, keeping their limits and status words, and the fact check gets them as evidence a claim can cite. They hold at most 40,000 characters together. A named file that cannot be read stops the draft before any model call, and Settings warns when you save one. To draft posts about Kazma itself, name `docs/docs/guide/what-is-kazma.md`. The Composer shows which files a draft was written from (`x_api/references.py`).
- **Post length** (Settings → X, `connectors.x.drafting.post_length`): short (one sentence), standard (up to two) or full (as many sentences as the post needs; the default), always within X's limit. It is the length in the language contract the drafter and every check read, for posts written by Generate and by `x_draft_posts`; replies keep **Reply length**. Posts took the reply length until 2026-10-26, and the safety check rejected a three-sentence post for it.
- **Thinking models**: every X model call (drafting and the checks) asks the model for its answer without hidden reasoning, where the provider has a switch for it (DeepSeek's API does). Each call's token limit is sized for the answer, and a thinking model's reasoning counts against it: with `deepseek-flash` the evidence check spent its whole limit thinking and returned nothing. A check whose reply is still cut off says "cut off at its token limit".
- **Reply to** accepts a numeric post ID or an X post URL. Choose **Quote** for an immediate quote. After publication the next draft starts independently. **Continue thread** targets the post just published. Loading a saved text draft clears the previous target and media.
- **Review** shows the text, account ID, action, target and any media IDs. Scheduling also shows the time in the browser's zone and UTC. Verify the account in Settings first. If the account or saved text changed, reload and review again.
- **Audience** is the account visibility last returned by X. It can change on
  X without Kazma knowing. Treat unknown visibility as public. If the recorded
  audience changes before dispatch, cancel the old booking and review a new one.
  A post booked while the audience was unknown still goes out once you verify
  the account.
  يعتمد الجمهور على آخر حالة أعادها إكس. قد تتغيّر هناك دون علم الوكيل،
  لذا تعامل مع الحالة المجهولة على أن المنشور علني. يبقى الحجز الذي أُنشئ
  والجمهور مجهول ساريًا بعد التحقق من الحساب.
- **A draft that did not go out** can be posted or scheduled again: after X
  refused it, after a request that never left, or after you cancelled its
  booking, with another picture if you like. A draft that is still booked, was
  published, or whose result is unknown is never sent again.
  يمكن نشر المسودة أو جدولتها مجددًا إذا رفضها إكس أو لم يصل الطلب أو ألغيت
  حجزها، ولو بصورة أخرى. لا تُعاد مسودة محجوزة أو منشورة أو نتيجتها مجهولة.
- **Use** on a saved `save_proposal` draft stamps `proposal_id`. On post or schedule the **stored** text wins over whatever is in the box; then **that draft** is marked used (posted or scheduled, with the tweet or booking id). Its siblings in the same set stay in **Drafts** — until 2026-09-25 posting one draft hid the whole set, and a partly posted set aged out on the 14-day clock meant for spent ones. Editing the box after Use clears the id on the client so a later type-in is not rewritten. An id that does not name exactly one saved draft (unknown, or a bare id of a multi-draft set) returns **400** — one post, one draft, the same rule the chat gate applies.

**Planner (X-only)**

- Upcoming X posts from `GET /api/x/queue`, with a date-time field + **Reschedule** and **Cancel** (`POST /api/x/queue/{operation_id}/reschedule` and `.../cancel`). Each carries the revision it read: a booking that changed meanwhile answers **409**, so a stale page never moves a post it did not show. The Scheduled page uses the same two routes.
- **Posted** rows: open on X, **Reply** (loads the id into the composer), **Delete** (`POST /api/x/delete` — confirm first). Chat `x_delete_post` is still always-HITL.
- **Drafts** from `GET /api/x/drafts` (artifact store `list_proposals`). The agent reads the same drafts with the `list_proposals` tool (read-tier, no approval), which also shows which drafts went out and how. `save_proposal` gives each X draft's length as X counts it, and marks one that is too long.
- **Audit** from `GET /api/x/audit` (`x_audit.db`).
- **All clocks** → `/scheduled` (cron + X together). The Studio queue stays X-only so a reminder job does not sit next to a tweet.

The composer supports immediate quotes. You can schedule text posts and
replies with verified attachments that will still be valid at the scheduled
time. Moving a post in Calendar asks you to review the account, attachments,
target, text and new time together.

يمكن جدولة المنشورات والردود بمرفقات تبقى صالحة حتى موعد النشر. راجع الحساب
والمرفقات والهدف والنص والموعد الجديد عند تغيير الوقت في التقويم.

Choose **Upload image to X** to preview a JPEG or PNG up to 4 MiB.
Confirming this step transfers the original file, including any metadata.
It does not publish. Confirm the post separately. The latest receipts are
listed here after reload, including interrupted transfers.

اختر **رفع صورة إلى إكس** لمعاينة صورة JPEG أو PNG. ينقل التأكيد الملف الأصلي
ببياناته المضمّنة إلى إكس. يتطلب نشر المنشور تأكيدًا مستقلاً.

An upload needs a verified account, publishing permission, a description of
1–1,000 characters and a confirmed lifetime from X. Kazma keeps a receipt
bound to this space, the file, description, account and credentials. An
identical request can recover the same receipt. A missing or interrupted
confirmation stays unavailable. Do not resend it. Check the account on X.
If the first step never reached X, or X refused it, nothing was uploaded and
you can upload the image again at once. To correct a description, upload the
same image with the new one: only the words are sent and the media ID stays.
Until X confirms them, posts with that image are held.
The local window ends at the earlier of X expiry or 24 hours, with a minute
reserved before sending. Attachments are checked again when a booking fires.
The transfer audit excludes the file bytes and description.

In **Studio → Choose supporting passages**, select a subject and one of
its approved Knowledge libraries. The default voice uses the named default
library when Knowledge is enabled. Read complete passages from indexed
documents or saved web pages. Studio never fetches a URL here. Select up to
six passages of up to 6,000 characters each, in priority order, within the
40,000-character combined limit including files. For undated sources, enter
the verified original publication date. If you cannot verify it, leave that
passage out. Review the list before sending it to the configured models.

في **الاستوديو ← اختيار نصوص داعمة** اختر الموضوع ومكتبة معتمدة واقرأ
النصوص من المستندات أو صفحات الويب المحفوظة. لا يُفتح أي موقع. أضف حتى
ستة نصوص حسب الأولوية، وأدخل تاريخ النشر الأصلي بعد التحقق منه إن لم يكن
مسجّلًا. استبعد النص إذا تعذّر التحقق من تاريخه. راجع القائمة قبل إرسالها
للنماذج المضبوطة.

In **Settings → X → Approved notes**, enter a public fact, release note,
correction or writing preference. Give the original date and last valid day
in UTC. Review the entire list for the verified account when saving.
Omitting an entry withdraws it. Studio lets you select up to six approved
notes alongside the passages and files within the same character budget.
Preferences guide drafting only. The verifier receives the factual sources.
Declining a draft never creates an approved note.

Every note needs a kind, a title (1–100 characters), public text (up to 1,200
characters, no keys or tokens, no spaces at either end), and both dates, the
end on or after the start and within one year. For example:

| Kind | Title | Text | From → until |
|---|---|---|---|
| release | Kazma 0.22.2 is out | Kazma 0.22.2 adds invitations by email, a clearer approval card, and image and voice models that still answer. | 2026-12-17 → 2027-02-28 |
| fact | Kazma is open source | Kazma is open source under the MIT licence. You install it on your own computer or server; your chats and memory stay there. | 2026-12-01 → 2027-11-30 |
| correction | Spaces is off until you turn it on | Correction: Spaces is opt-in. An install shares nothing between people until its owner switches Spaces on. | 2026-12-17 → 2027-06-30 |
| preference | How to write Kazma's name in Arabic | Write the name as كاظمه and treat it as feminine: كاظمه تقترح، وأنت تقرّر. | 2026-12-17 → 2027-12-16 |

في **الإعدادات ← إكس ← ملاحظات معتمدة** أضف حقيقة عامة أو ملاحظة إصدار
أو تصحيحًا أو تفضيلًا أسلوبيًا. حدّد التاريخ الأصلي وآخر يوم للصلاحية
بالتوقيت العالمي. راجع القائمة بالكامل للحساب الموثّق عند الحفظ. الحذف
يسحب الاعتماد. اختر حتى ست ملاحظات مع النصوص والملفات ضمن الحد المشترك.
التفضيلات للصياغة فقط ولا تصل إلى المدقّق كدليل. رفض مسودة لا يعتمد أي ملاحظة.

كل ملاحظة تحتاج نوعًا وعنوانًا (من حرف إلى 100) ونصًا عامًا (حتى 1200 حرف، بلا مفاتيح
أو رموز، وبلا مسافة في أوله أو آخره)، وتاريخين: النهاية في يوم البداية أو بعده وضمن
سنة واحدة. مثال: النوع «حقيقة»، العنوان «كاظمه تعمل بالعربية والإنجليزية»، النص
«كاظمه مساعدة مفتوحة المصدر تستضيفها بنفسك، وتعمل بالعربية والإنجليزية بالقدر نفسه.»،
من 2026-12-17 إلى 2027-12-16.

For a generated post with selected passages, notes or reference files, booking binds the
ordered sources and their versions. If a source changes or loses permission
before publication, Kazma holds the post for everyone. Check the references
and generate a new draft. Manually rewritten posts have no saved source binding.

A source past its age limit (the subject's evidence age, 30 days without a
subject) does not stop you. Studio tells you its age before you post, schedule
or reschedule, and the booking then goes out at its time. If a source passes
the limit after you booked and you were not told, the post is held. Reschedule
it to confirm. Drafts saved before 2026-12 kept no version of their reference
files. You can still post them, and Studio says the version was not recorded.

تُعلّق المسودة المستندة إلى مصادر إذا تغيّر أحدها أو تعذّر الوصول إليه. راجع
المراجع وأنشئ مسودة جديدة. لا ترث المنشورات المعاد تحريرها يدويًا إثبات مصادر
المسودة الأصلية.

لا يمنعك مصدر تجاوز حد عمره (عمر الأدلة في الموضوع، أو ٣٠ يومًا دون موضوع).
يذكر الاستوديو عمره قبل النشر أو الجدولة أو تغيير الموعد، ثم يُرسل المنشور في
موعده. إذا تجاوز المصدر الحد بعد الحجز ولم تُبلّغ بذلك عُلّق المنشور، فأعد
جدولته لتأكيده. لم تحفظ مسودات ما قبل ديسمبر ٢٠٢٦ إصدار ملفاتها المرجعية.
يمكنك نشرها، ويذكر الاستوديو أن الإصدار غير مسجّل.

يتطلب الرفع حسابًا موثّقًا ووصفًا من حرف إلى ألف حرف ومدة صلاحية مؤكدة من
إكس. الإيصال خاص بالملف والوصف والحساب ومفاتيحه والمساحة. إذا انقطع التأكيد
فتحّقق من الحساب ولا تكرر الرفع. تُفحص الصلاحية مرة أخرى عند موعد النشر.
إذا لم تصل الخطوة الأولى إلى إكس أو رفضها فلم يُرفع شيء، ويمكنك الرفع مجددًا
فورًا. لتصحيح الوصف ارفع الصورة نفسها بوصفها الجديد: تُرسل الكلمات فقط ويبقى
معرّف الوسائط. تُعلّق المنشورات التي تحمل الصورة حتى يؤكد إكس الوصف.

## Fail-safes (X rules / ToU)

These are Kazma caps **on top of** X's own quota. They fail closed.

| Guard | Default | Why |
|-------|---------|-----|
| Always-HITL (`ALWAYS_HITL_TOOLS`) | `x_post`, `x_delete_post`, `x_schedule_post`, `x_cancel_scheduled_post`, `x_api_act` | Chat/agent tools: human sees the exact text, or the whole call. YOLO / grants / HITL-off cannot skip. Web Studio does not call these tools — the operator click *is* the approval. |
| Drafted, shown, then posted | `x_post`, `x_schedule_post`, `book_x_post` | A draft the agent saves (`save_proposal`) is never published in the same turn: the agent shows it and stops, and you ask to post it in a later message. Then the card says what it does — "Publish to X — public, can't be undone", the post shown whole, a **Post now** button (the other X cards say "Schedule post", "Delete post" or "Cancel scheduled post") — on the web and in Telegram, Discord and Slack. It offers no "Allow tool", YOLO or "Approve for task": those answers are refused and approve nothing. (2026-10-16: "check the metrics" ended in a post approved as part of the reading.) |
| Official API only | `POST /2/tweets` | Automation must use the API, not the website. |
| Every other write asks | `x_api_act`: like, follow, block, a DM, a list... | One card per call, "Act on X with your account — others may see it", the operation and its values shown; **Run on X** approves that call only. No swarm worker may call it. |
| No write retry | network drop ≠ second POST | Avoids double-posts. |
| Length | 280 weighted characters, or 25,000 with X Premium | Kazma reads the subscription from X when it verifies the account. `connectors.x.max_chars` can set a lower limit. URLs and emoji use the server parser. |
| @mentions | max 2 (excluding your handle) | Unsolicited mention spam. |
| `$cashtags` | max 1 | Ticker spam. |
| Hashtags | max 4 | Hashtag stuffing. |
| Duplicate hash | 30 days | Identical automated copies. |
| Volume | 8/day, 80/30d | Local rolling-window defaults, independent of X endpoint limits and billing. Raise only after checking your account's permissions and budget. |
| User-Agent | `Kazma/<ver> (self-hosted; official X API v2)` | X requires a UA. |

A plan of posts and reposts is booked ahead. Each booking is approved once, on its card, and then fires unattended while the server is running. A photo is uploaded at booking (`file_path` and `alt_text` on `x_schedule_post`, or `x_upload_media` first). It is not uploaded again when the post fires. A repost that should fire unattended is `x_schedule_repost`, with the same caps and the same rule that an unknown outcome is never retried. A repost through `x_api_act` asks every time. Mention auto-reply mode is not changed by any of this.

خطة المنشورات وإعادات النشر تُحجز مسبقًا. كل حجز يُوافق عليه مرة واحدة في بطاقته، ثم يُنشر دون حضور ما دام الخادم يعمل. الصورة تُرفع عند الحجز (`file_path` و`alt_text` في `x_schedule_post`، أو `x_upload_media` أولًا)، لا عند موعد النشر. إعادة النشر التي تُنفَّذ دون حضور هي `x_schedule_repost`، بنفس الحدود، ونتيجة غير معروفة لا تُعاد محاولتها. إعادة النشر عبر `x_api_act` تطلب الموافقة في كل مرة. وضع الرد التلقائي على الإشارات لا يتغير.

A post carries photos, a GIF or a video when `x_upload_media` uploaded them first and `x_post` / `x_schedule_post` name their `media_ids` (up to four). Polls and quote posts stay off: `POST /2/tweets` is reached only through `x_post`, which sends text, a reply target and media. A post's public counts are read only on request, by `x_status` with `metrics=true`. X's [create-post reference](https://docs.x.com/x-api/posts/create-post) currently restricts quote posts to Enterprise; the [pricing guide](https://docs.x.com/x-api/getting-started/pricing) describes usage credits. Check the Developer Console for your own access and budget before enabling a richer-content increment. Any such increment must retain the same approval and durable publication contracts.

## Tools

| Tool | HITL | What |
|------|------|------|
| `x_status` | no | Configured?, handle, remaining caps, the latest posts. `recent` (1–50, default 5) and `offset` page through every post Kazma made: `posts_total` is how many there are, and `next_offset` the next page's offset until it is null; each post's time is given in the cron time zone. With `metrics=true` it also reads each listed post's likes, reposts, replies, quotes, bookmarks and impressions from X (one read from the X read budget); a post X did not return is listed in `metrics_missing`, and a failed read in `metrics_error` -- a missing count is never shown as zero. Never returns secrets. |
| `x_post` | **always** | `text`, optional `reply_to_id` for a thread hop. Chat path requires a resolvable `proposal_id` (stored draft wins). |
| `x_delete_post` | **always** | `tweet_id` from a previous post. |
| `x_schedule_post` | **always** | `text` + `when` (`5m`, `1h`, or an ISO time such as `2026-12-01T09:00` in the cron time zone) + optional `reply_to_id`. One post, one time: a recurring time is refused. Approve once at booking. A photo passed as `file_path` (with `alt_text`) is uploaded at booking. The reply gives the stored time and state, and says `ok` only when the post is scheduled. |
| `x_schedule_repost` | **always** | `tweet_id` + `when`. Approve once. The repost fires unattended, under the same caps, and an unknown outcome is not retried. |
| `x_list_scheduled` | no | List scheduled X posts and their status. |
| `x_draft_posts` | no | `brief` + `count` (1–3). Writes X posts the way X Studio's Generate does -- the X model, the reference documents set in Settings → X, the four checks -- and saves them to X Studio's **Drafts** under the running turn, so they are never published in the turn that wrote them. Answers with each draft's id, text, X length and check verdicts. The model is told to use it for any X post it is asked to write; `save_proposal` is for text the user gave word for word. Nothing is sent to X. |
| `x_download_media` | no | `post` (an x.com / twitter.com link, or the post id). Downloads the video, GIF or photos attached to a public post through the official X API (one read from the X read budget) into the workspace's `downloads/x` folder -- a video at the highest quality under 50 MB, the most a chat can be sent -- and answers with the paths for `send_file`. Only X's media hosts are fetched. |
| `x_cancel_scheduled_post` | **always** | Cancel a scheduled post before it fires (releases reserved quota). |
| `x_account` | no | The account's followers, following, posts and lists, how each changed since it was last asked, and its user id; `followers=true` also lists the newest followers. |
| `x_upload_media` | yes | `file_path` (a workspace photo, GIF or video; srt or vtt subtitles), `alt_text`, `for_dm`. Uploads it in 1 MB pieces, waits while X processes a video, sets the alt text, and answers the `media_id`. Nothing is posted: an upload no post uses expires on X. |
| `x_api_operations` | no | `search`, `area`, `kind`. Finds any operation of X's own API spec, with the values it takes and whether Kazma can call it now (and which sign-in it lacks). Offline: it reads Kazma's copy of the spec. |
| `x_api_read` | no | `operation`, `path`, `query` (a stream also `max_events`, `seconds`). Any read of the X API, one read from the X read budget; X's answer comes back fenced as outside text. |
| `x_api_act` | **always** | `operation`, `path`, `query`, `body`. Any other write of the X API, one approved call at a time. |

These tools are the **chat** path. X Studio posts through `publish_x_post` / `book_x_post` / `delete_x_post` directly. Swarm workers stay capped by the commitment swarm-scope (outbound CRITICAL denied by default). A `proposal_id` is required on chat `x_post` / `x_schedule_post` — the commitment resolver rewrites `text` to the stored draft.

## The whole X API

Kazma keeps a copy of X's own [OpenAPI spec](https://api.x.com/2/openapi.json)
(`kazma_core/x_api/x_api_operations.json`, rebuilt with
`python scripts/x_api_catalog.py --write`; without `--write` it says what X
added or removed). Every operation in it -- 268 in spec 2.175 -- is one of:

- a **read** (`x_api_read`): search posts, a user's posts, followers and
  following, likes, reposts, quotes, bookmarks, lists, direct messages,
  Spaces, trends, news, communities, usage...;
- a **stream** (`x_api_read` too): read for at most 60 seconds or 100 events,
  then closed;
- a **write** (`x_api_act`): asks every time;
- **refused**, with the reason: posting and deleting a post are `x_post` /
  `x_delete_post` (drafts, caps, the duplicate rule, the proposal check); a
  media upload is `x_upload_media`; an operation whose answer is a credential
  (a stream key, a bot token) is not called; one whose body is a file is not
  sent.

Before anything is sent, the call is checked against the spec: each path value
against its pattern (a separator, `..` or a space is refused), only the query
values the operation declares, each against its type, allowed values and
range, and only the body fields it takes, the required ones present, 64 KiB at
most. Every call writes the X audit log; every read takes one read from the X
read budget; a write is never retried.

X accepts three kinds of sign-in, and each operation names which:

| Sign-in | Where | What it adds |
|---------|-------|--------------|
| The four OAuth 1.0a keys | Settings → X (above) | Most of the API, as the account. |
| **Sign in with X** (OAuth 2.0 with PKCE) | Settings → X → The whole X API | The operations X answers only to it (adding and removing bookmarks, joining a call, a Space's buyers, a DM's media, the developer account), with permissions you choose on X's consent page. |
| The app's **Bearer token** | Settings → X → The whole X API | App-only reads (usage, compliance jobs, post counts, trends by place) and the streams. |

Kazma uses the OAuth 1.0a keys when X accepts them, then the OAuth 2.0
sign-in (only when it was granted the permissions the operation lists), then
the Bearer token.

**Sign in with X:** in the X developer console, turn on OAuth 2.0 for the app
(User authentication settings, type Web App), register the callback address
Settings → X shows (`<your Kazma address>/api/x/oauth2/callback`), and copy the
OAuth 2.0 client ID (and its secret, for a confidential client) into Settings
→ X. **Sign in with X** opens X's consent page in the same tab and comes back
to Settings. Kazma asks for X's long-standing permissions (posts, users,
follows, likes, lists, blocks, mutes, bookmarks, media, direct messages,
Spaces, and `offline.access` so the sign-in renews itself); **Ask for every
permission X lists** adds the newer ones, which X can refuse for an app it has
not approved for them. The access token lasts two hours and is renewed before
it runs out. The tokens are kept in the vault, never shown, and never restored
from a settings backup; **Sign out of X** forgets them.

Every operation costs what X charges for it under your X API plan; the X read
budget (Settings → X) bounds Kazma's reads.

## Scheduled posts

X has **no native scheduled-post API** — the `/2/broadcasts/scheduled` endpoint schedules live *video* streams (it needs an RTMP `source_id`), and `POST /2/tweets` has no scheduling field. So Kazma owns the clock: a scheduled post is stored in `kazma-data/x_scheduled.db` and the scheduler fires `POST /2/tweets` directly at the appointed time (the same client-side pattern X's own docs describe).

- **Approve once at booking.** `x_schedule_post` is always-HITL; you approve the exact draft + time when you book it. The fire is deterministic (no LLM re-reading the post).
- **Caps + dedupe are reserved at booking.** Pending scheduled posts count toward the daily/monthly caps and the 30-day duplicate rule, so the schedule cannot be used to exceed them.
- **Double-post guard.** A failed fire is never auto-retried on an ambiguous error (we can't know whether it reached X). A 429 is deferred by the Retry-After window (bounded). A provably unsent post (the request never left, `not_sent`) is tried again a minute later, three tries in all, inside the five-minute window; anything else is marked failed and you're notified. One row that fails does not stop the rows due after it: it is held, with a notice.
- **Rebooking.** Booking the same draft again after it was cancelled, failed or expired is a new booking at the new time. While it is still booked at another time the answer is a conflict, never "scheduled". Finished bookings are kept 90 days, then pruned.
- **Kill-switch.** `KAZMA_X_SCHEDULE=0` disables scheduling (and `KAZMA_X_POST=0` disables posting entirely).

**Timing limitation:** a scheduled post fires only while the Kazma server is
running. After a missed time, it can run within the five-minute grace period;
later work is held for review and rescheduling. There is no unlimited catch-up.
The server owns the UTC clock and dispatch is best effort. Local daylight-saving
gaps are refused; ambiguous local times need an explicit UTC offset.

Manage the X content calendar in **X Studio** (`/x`). Open **All clocks** (or `/scheduled`) when you also need cron jobs. Chat tools stay in sync with both stores.

### Plan a campaign

Open **Calendar → Plan a campaign** after verifying the account. Each operator
can keep one active plan per space. Enter an objective, an occasion and its
confirmed date, then draft up to 12 standalone text posts. The planning
estimate multiplies the optional unit cost you enter in US cents by all slots.
It excludes fees and does not represent actual spend.

Review each post separately in the original browser time zone. Saving a plan
never books it. The report links each reviewed slot to its reservation and
keeps the original revision even after edits to the plan. If a response is
lost, refresh the report and inspect the queue before continuing. Use the
queue to reschedule or cancel individual bookings. A cancelled slot remains
locked. Closing the plan removes the working drafts and leaves bookings active.

A value that cannot be saved, such as a fraction of a cent or an incomplete
date, keeps its last saved value while everything else is saved. The message
beside the field says what to correct, and Studio names the field until then.

من **التقويم ← خطّط لحملة** اختر الهدف والمناسبة وأكّد تاريخها. تتسع الخطة
لـ١٢ منشورًا نصيًا مستقلًا. التكلفة تقديرية حسب السعر الذي تدخله بالسنت
الأمريكي لكل منشور. حفظ الخطة لا يجدول شيئًا. راجع كل منشور وموعده على حدة
في المنطقة الزمنية الأصلية. عند انقطاع الاتصال حدّث التقرير وافحص قائمة
الانتظار قبل المتابعة. غيّر الموعد أو ألغِ الحجز من القائمة. إغلاق الخطة لا
يلغي الحجوزات ويبقى موضع المنشور الملغى مقفلًا.

إذا تعذّر حفظ قيمة، مثل كسر من السنت أو تاريخ غير مكتمل، تبقى آخر قيمة محفوظة
لها ويُحفظ كل ما عداها. تظهر رسالة التصحيح بجانب الحقل ويذكره الاستوديو حتى
تصحّحه.

## Ordered text threads

Choose **Split into thread** under a long draft. Choose numbering such as
1/3 or ١/٣, or omit it. The splitter counts URLs, emoji and numbering using
the same weighted limit as publication. It copies text into editable segments
and leaves the original draft intact. It refuses to cut a word or silently
drop segments. Saving for review and publishing remain separate actions.

The **Threads** tab stores 2–25 ordered text segments. Edits and reordering use
the same server composer autosave and revision conflict checks. Save the thread
for review; all segments reserve quota in one transaction. Insufficient quota
or a duplicate rolls back the entire reservation.

Approve the whole saved order and exact account revision. Each segment uses
the ordinary publication service and the confirmed predecessor's post ID as
its reply target, following the official [reply API](https://docs.x.com/x-api/posts/manage-tweets/introduction).
A thread is several remote posts, so partial publication is possible. It stops
on any failed or uncertain send. A new approval resumes only known unsent
segments; confirmed posts are skipped. An uncertain segment blocks resending
until exact receipt reconciliation proves its outcome. Similar text is not proof.

Refresh review after an expired approval or interrupted execution. This grants
no send permission. Cancel remaining posts to release unsent commitments;
already published and uncertain posts remain recorded. Threads are attended
immediate publication; their remaining segments are never dispatched by the
schedule loop. To revise immutable reviewed text, cancel its unsent remainder
and create a new thread. The review history retains actors and revisions.

## Operations and recovery

**Publishing controls → Delete closed conversation content** is off by
default. An administrator can choose 30, 90, 180 or 365 days and confirm
permanent cleanup separately. It covers all X accounts in this Space.
The hourly X cycle processes up to 500 eligible records per Space, oldest
first. The period starts at last update or archive, whichever was later.
Posted and skipped conversations qualify, as do archived failed or pending
drafts. Open escalations, active work and uncertain outcomes stay available
for review. Expiry removes the local conversation, draft, review snapshots
and reply notices. Linked evaluation cases disappear from reads, comparisons
and exports. The hourly cycle removes their stored copies and withdraws
affected release reports. Tuning exclusions and identifiers remain for
duplicate prevention. Restore over
this installation reapplies expiry. Published posts, the separate API audit,
exported files and existing backup archives have separate lifetimes.

في **ضوابط النشر** يستطيع المسؤول اختيار حذف محتوى المحادثات المغلقة بعد
30 أو 90 أو 180 أو 365 يومًا من آخر تحديث أو أرشفة، مع تأكيد مستقل.
الخيار متوقّف افتراضيًا ويسري على جميع حسابات إكس في المساحة. تعالج
الدورة حتى 500 سجل في الساعة. تبقى الحالات المفتوحة والنتائج غير المؤكدة
ومعرّفات منع التكرار وطلبات إيقاف الردود. تُحجب حالات التقييم المرتبطة
وتحذف الدورة نسخها وتسحب تقارير التأهيل المتأثرة. لا تُحذف المنشورات على إكس
أو سجلات واجهة البرمجة المستقلة أو الملفات المصدّرة أو النسخ الاحتياطية السابقة.

When restoring a universal backup or importing a migration bundle over
an existing installation, Kazma carries later local X opt-outs into the
restored data. Suppression keys stay in their original Space. A backup on
a different machine cannot know about later opt-outs from an unavailable
installation. Reconcile those records before resuming replies.

عند استعادة نسخة احتياطية شاملة أو استيراد حزمة ترحيل فوق تثبيت قائم،
تحتفظ كاظمه بطلبات إيقاف الردود الأحدث في مساحاتها الأصلية. إذا لم يتوفر
التثبيت الأصلي، فراجع طلبات الإيقاف اللاحقة قبل استئناف الردود.

In **Activity**, a publishing control can record a hold before there is
an operation ID. Look for a bilingual reason such as `[x.pause_schedule]`
or `[x.source_changed]`. The hold audit records the decision stage, a fixed
reason and the operation ID when available. It excludes draft text, request
bodies, addresses and recipient details. If the audit database cannot
confirm a hold, the publication database keeps a separate receipt. After
recovery Activity combines the two by receipt ID. The manual audit purge
includes these receipts. If neither store can write, the action stays
blocked and Kazma logs an error. A missing entry never proves that X received a request.

في **النشاط** قد ترى سبب التعليق قبل إنشاء معرّف للعملية. يحتفظ سجل التعليق
بمرحلة القرار وسبب ثابت باللغتين ومعرّف العملية إن وُجد، دون المسودة أو بيانات
المستلم. إذا تعذّر تأكيد الحفظ، يُحفظ إيصال مستقل في قاعدة النشر. بعد
التعافي يجمع النشاط السجلّين دون تكرار الإيصال. يشمل الحذف اليدوي الإيصالات.
إذا فشل الحفظ في القاعدتين يبقى الإجراء معلّقًا ويُسجّل خطأ. غياب السجل لا يثبت وصول الطلب إلى إكس.

**Operations health** reports process loop heartbeats, last successful cycles,
tenant operation/reply states, model usage, repair lag and undelivered notices.
Three consecutive loop failures enqueue one incident notice; a recovery enqueues
one recovery notice. Delivery uses existing ops routing and requires an
acknowledgement. Missing routing leaves a visible retry backlog. Reported usage
is historical measurement; it is not an attestation that a model is available now.

| Incident | Operator action |
|---|---|
| Authentication or write denial | Check the account's app permissions; regenerate revoked credentials in Settings and Test the account identity. Re-review work bound to old credentials. |
| Model/checker unavailable | Leave draft mode in place, fix the exact selected endpoint and rerun the candidate. Unknown checks cannot authorize auto publishing. |
| Database refusal or repair backlog | Restore database availability and replay result projections. Never retry the remote send merely because a projection failed. |
| Rate limiting | Review the stored defer-until time and account quota. Typed 429 refusals may defer schedules; uncertain requests cannot retry. |
| Unknown send | Check on X looks for a possible match. Open it and confirm only the exact publication. Kazma rechecks the match before linking it. Missing or ambiguous results leave the reservation intact. An exact operation receipt can repair the record automatically. |
| Stopped or stale loops | Check the process and health timestamps; restore the service through its managed guard. Late schedules remain held. |
| Restore or rollback | Pause writes first. Restore the registered stores together; account Test and explicit resume are required. Restored thread approvals are invalidated and old work remains held. |

The engineering restore rehearsal uses a real isolated bundle and verifies that
published receipts survive, interrupted sends become unknown and queued work is
held. Managed legacy projections are excluded from an older pending-only
scheduler. This does not measure production recovery time or qualify an account.
Before production rollback, back up the installation and keep writes disabled
until its account and operation inventory have been reviewed.

Campaign slots run once. The report describes local booking and publication
outcomes. It cannot measure reach, engagement or factual accuracy.

## Audit log (2026-08)

Every X API call is recorded in an append-only audit trail —
`kazma-data/x_audit.db` (SQLite WAL): local date-and-time with timezone,
action (`post` / `reply` / `delete` / `verify_credentials`), endpoint, HTTP
status, tweet id, the **full request payload and full response body**
(success, HTTP error, and network failure alike), and duration. The hook
lives at `XClient._request` — the single choke point covering the native
skill, `/api/x/*`, and scheduled tweets. Recording is best-effort and never
blocks the call. Inspect with any SQLite browser or
`query_x_audit(action="post", limit=50)`; nothing is auto-pruned
(`purge_x_audit(older_than_days=…)` exists if you ever want retention).

## Honest limits

- Your X Developer Console is the source of truth for account access, usage credits and spend; Kazma's local caps do not establish an X allowance.
- An Automated label is **your** action in X settings; Kazma cannot flip it.
- If keys leak, regenerate them in the dashboard, then Settings → X → Disconnect and save the new four. (Until 2026-11-17 Disconnect wrote empty values, which the settings store refuses over a stored secret, so the four keys stayed; it deletes them now.)
- Some operations need an X plan above the basic one (the firehose streams, full-archive search); X answers those with its own refusal, which Kazma shows as it is.

## Replying to other people's posts

This page covers posting and scheduling from your own account. Replying when
the account is **mentioned** — locked against/support cards, or a summon
emoji/word for one-offs — is [X auto-reply](./x-auto-reply.md). Same
credentials, ToU policy, and audit log. Conversations on X Studio is the
summon log (Approve / Deny / Retry / Delete).
