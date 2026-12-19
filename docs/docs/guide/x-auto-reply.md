---
id: x-auto-reply
title: X auto-reply
sidebar_label: X auto-reply
description: Mention the account and Kazma drafts a reply — declared sides, summon emoji, quotes, and Conversations.
---

# X auto-reply

> This page is published at [kazma.ai/docs/x-auto-reply/](https://kazma.ai/docs/x-auto-reply/) ([Arabic](https://kazma.ai/ar/docs/x-auto-reply/)).

X Studio composes and reviews posts, schedules approved text, and keeps
conversations with their original sources. Automatic replies are off by
default. Start in draft mode. Publishing uses the official X API and the
same connector credentials and local caps as [X publisher](./x-publisher.md).

A daily job that posts or reposts at run time is refused when nobody can
approve the card. Book the posts and the reposts ahead in X Studio's
scheduler (or with `x_schedule_post` / `x_schedule_repost`). Each booking
is approved once. Photos are uploaded then, with alt text, not at fire
time. The fire does not ask again. This does not turn mention replies
from draft to auto.

المهمة اليومية التي تنشر أو تعيد النشر وقت تشغيلها تُرفض حين لا أحد يوافق على البطاقة. احجز المنشورات وإعادات النشر مسبقًا في مجدول استوديو إكس (أو بـ `x_schedule_post` و`x_schedule_repost`). كل حجز يُوافق عليه مرة. الصور تُرفع عند الحجز مع نص بديل، لا وقت النشر. النشر نفسه لا يطلب موافقة ثانية. هذا لا يحوّل ردود الإشارات من المسودة إلى التلقائي.

## Guided setup

In X Agent, choose **Guided setup**. Select a job, review the proposed
defaults, then connect and test your account. Choose a model, add a subject,
choose a voice and set limits. Support, research and official jobs start new
subjects in informative mode. Select at least one approved library for each.
Existing subjects keep their own rules. Custom keeps the current form values.

Try a sample before saving. A preview can use the configured model and its
budget. It cannot post. The timer measures this page from verified identity
to the first successful preview. It resets on reload or account change.
Use **Limits** to review the selected job's maximum reply permission.
Every new job starts with drafts only. The saved limits belong to the
verified account. Switching jobs requires a new evaluation before automation.
Only **All settings** offers automatic mode.

من وكيل إكس اختر **الإعداد خطوة بخطوة**. راجع اقتراحات المهمة ثم اربط الحساب
واختبر الاتصال. اختر النموذج والمواضيع والمكتبات والأسلوب والحدود. جرّب مسودة
قبل الحفظ. قد تستهلك المعاينة من ميزانية النموذج ولا تنشر شيئًا على إكس.
يبدأ قياس الوقت بعد التحقق من الحساب وينتهي عند أول معاينة ناجحة في الصفحة.
راجع في **الحدود** أقصى صلاحية للرد لكل مهمة. تبدأ المهام الجديدة
بالمسودات فقط وترتبط الحدود بالحساب الموثّق. يتطلب تغيير المهمة تقييمًا
جديدًا قبل التشغيل التلقائي. الرد التلقائي متاح من **كل الإعدادات** فقط.

### Voice preview

Choose an Arabic variety or a bilingual reply. The bilingual option asks for
the same claim on two lines within the shared post limit. A script check can
catch a missing language. A reviewer still needs to compare the meaning.
The voice editor recognizes a short list of phrases in either language,
including “Reply in formal Arabic, keep it short”. It shows a proposed
change and leaves unsupported or contradictory requests untouched.

اختر اللهجة أو جرّب الرد باللغتين ضمن حد واحد للمنشور. راجع تطابق المعنى
في السطرين. يقبل المحرّر عبارات محددة مثل «رد بالفصحى، اختصر» ويعرض التغييرات
قبل تطبيقها. تبقى الإعدادات كما هي إذا تعذّر فهم الطلب كاملًا.

## Publishing controls

Open **Publishing controls** in X Studio as an administrator. **Pause all X writes**
stops new API writes in this space, including deletes, generic actions and upload
steps. A request already sent may finish. You can still read and draft. The
smaller switches pause automatic replies or scheduled publishing separately.
Select individual subjects to require manual review. A combined response
stays for review if any matched subject is paused. Clearing a subject pause
does not publish drafts already waiting for review.
إذا كان أحد المواضيع المطابقة معلّقًا فالمراجعة مطلوبة للرد كاملًا. رفع
التعليق لا ينشر المسودات التي تنتظر المراجعة.
Watch requires a person to review replies. Crisis holds all writes. Resuming
does not override environment switches or a restore hold. Review and reschedule
bookings made before a scheduled pause ended.

An administrator can review a short, public holding statement for the
verified account. **Prepare statement** copies it to the editor after
confirmation. This never lifts a pause. A separate confirmation is required
to publish when controls permit it. Avoid personal or confidential details.

يمكن للمسؤول مراجعة بيان قصير للنشر العام على الحساب المتحقق منه. ينقله
زر **تجهيز البيان** إلى المحرّر بعد التأكيد. يبقى الإيقاف ساريًا ولا ينشر
الوكيل البيان دون تأكيد مستقل عندما تسمح الضوابط.

Quiet hours use the named time zone, including intervals across midnight.
Blackout dates use the browser's local clock. Both windows include their
start and exclude their end. They apply to automatic replies and scheduled
posts. A person can still approve an immediate post outside a full stop.

X asks for no written approval of AI replies (its
[Developer Guidelines](https://docs.x.com/developer-guidelines), 17 November 2026).
It does ask for X's Automated label, a bio that says who runs the account, a way
to stop the replies, and replies only to people who spoke to the account first,
one for each mention. Confirm these for the verified account in Publishing
controls. Kazma cannot check them. Removing the confirmation stops automatic
replies. The quality report is a separate requirement.

The mentions reader accepts only a conservative set of direct requests for
automatic replies, such as “@account please explain …” or “@account اشرح لي …”.
It processes STOP and توقف before the normal trigger across the fetched batch,
with or without words like “please” and “من فضلك”, and reads a long post whole.
“Cancel my subscription” and ألغِ اشتراكي count too. “Cancel my order” does not.
An opt-out suppresses further mention replies for that account and recipient,
even after a handle change. The suppression record stores a digest of both X
IDs and the time. A missing or unreadable identity cannot authorize automation.
Polling cannot act on requests it has not received yet.

If Kazma read an opt-out by mistake, an administrator can undo it. The
conversation in the Inbox shows who asked, the words and when. Choose why,
then **Allow replies again**. Do this only if the person asked to hear from you
again, or if their words did not mean that. Kazma keeps who decided, when and
why. Nothing is sent: a held draft still needs your approval. A later request
to stop counts at once, and restoring an older backup does not change your
decision. Only a signed-in administrator can do this, not a token, a chat
command or the agent.

إذا فهمت كاظمه كلامًا على أنه طلب إيقاف بالخطأ، يستطيع المسؤول التراجع عنه. تعرض
المحادثة في الوارد من طلب وكلماته ومتى. اختر السبب ثم **السماح بالرد مجددًا**. افعل
ذلك فقط إذا طلب الشخص الردود من جديد أو لم تكن كلماته تعني الإيقاف. تحفظ كاظمه من
قرر ومتى ولماذا. لا يُرسل شيء، وتبقى المسودة المعلّقة بحاجة إلى اعتمادك. أي طلب
إيقاف لاحق يُحتسب فورًا، واستعادة نسخة أقدم لا تغيّر قرارك. لا يستطيع ذلك إلا مسؤول
سجّل دخوله، لا رمز وصول ولا أمر في المحادثة ولا الوكيل.

An opt-out also stops a reply you approve yourself, including after **Retry**.
If Kazma does not know who wrote the post, it reads the post on X once before
sending. If X does not answer, nothing is sent: check that the account can read
posts, then approve again. Replies to posts you paste with `/x roast` need that
read too.

إيقاف الردود يمنع أيضًا الرد الذي تعتمده بنفسك، حتى بعد **إعادة المحاولة**. إذا لم
يُعرف كاتب المنشور، تقرأ كاظمه المنشور من إكس مرة واحدة قبل الإرسال. وإن لم يجب
إكس فلا يُرسل شيء: تأكّد من أن الحساب يستطيع قراءة المنشورات ثم اعتمد الرد مجددًا.
وكذلك الردود على منشورات تلصقها مع `/x roast`.

The publication ledger reserves one reply per mention and account. A new
draft or key cannot bypass an existing reservation or uncertain outcome.
يحجز سجل النشر ردًا واحدًا لكل إشارة وحساب، حتى إذا تغيّر النص أو تعذّر تأكيد الإرسال.

Shadow evaluation uses the captured recipient digest and checks the original
request again. Older examples without that evidence can still produce a
draft, but cannot count as eligible for automatic posting. A simulated
approval cannot override the current pause, subject rules or a withdrawal.
Production checks activation and qualification again before sending.
Automatic replies and shadow evaluation use the username last verified by X.
A missing username holds automatic replies. After a rename, verify the new
username and review the new evaluation fingerprint before enabling automation.

تستخدم الردود التلقائية والمحاكاة آخر اسم مستخدم تحققت منه منصة إكس.
عند تغييره تحقّق من الاسم الجديد وراجع بصمة التقييم الجديدة قبل التفعيل.

**Archive** hides an exchange and its history from Inbox. A Space can set a
[retention period](./x-publisher.md#operations-and-recovery) for closed
conversations. Duplicate protection survives expiry. **Delete on X
and archive** requires confirmed deletion of the posted reply first. Neither
action erases backups. Unresolved cases and uncertain sends stay visible.

When declining a draft you can mark a language or dialect, tone or factual
issue. **Insights** counts these explicit decisions over the last 24 hours and
links to the appropriate editor. Feedback never updates a subject or trains a
model. Archived conversations drop out of the visible totals.

عند رفض المسودة يمكنك اختيار مشكلة في اللغة أو اللهجة أو النبرة أو المعلومات.
تعرض **المؤشرات** قرارات المراجعين خلال آخر ٢٤ ساعة وتربطها بالإعدادات المناسبة.
لا تُعدّل الملاحظات المواضيع ولا تُدرّب نموذجًا. تُستبعد المحادثات المؤرشفة.

تُخفي **الأرشفة** المحادثة وسجلها من الوارد. يمكن تحديد مدة الاحتفاظ
بالمحادثات المغلقة في ضوابط النشر. يبقى معرّف المحادثة لمنع تكرار
الرد. يتطلب **حذف في إكس وأرشفة** تأكيد حذف الرد المنشور أولًا. لا يمسح أي
من الإجراءين النسخ الاحتياطية. تبقى الحالات المفتوحة ونتائج الإرسال المجهولة ظاهرة.

تعيد المحاكاة فحص الطلب الأصلي وإذن الرد. يمكن استخدام الأمثلة القديمة
التي تفتقر إلى هذه الأدلة لصياغة مسودة فقط. وتبقى قيود الإيقاف وإلغاء
الاشتراك وصلاحيات المواضيع سارية أثناء المحاكاة.

The first pass looks for specific phrases indicating a safety concern, data
loss, privacy incident, legal matter, official inquiry or complaint. It can
miss paraphrases. These cases have no generated public reply. In Conversations,
choose **Assign to me** and record the resolution for the team. Review targets
are 15 minutes for safety, 30 minutes for data loss and privacy, two hours for
legal or official inquiries and four hours for complaints.

تتيح ضوابط النشر للمسؤول إيقاف كل إجراءات الكتابة على إكس أو تعليق الردود التلقائية أو المنشورات المجدولة فقط. بعد الاستئناف راجع الحجوزات السابقة وأعِد جدولتها. تُحسب ساعات الهدوء حسب المنطقة الزمنية المحددة وفترة منع النشر حسب الساعة المحلية للمتصفح.

لا تطلب إكس موافقة خطية على الردود بالذكاء الاصطناعي. لكنها تطلب شارة الحساب المؤتمت، ونبذة تذكر من يدير الحساب، وطريقة لإيقاف الردود، وردًا واحدًا لمن خاطب الحساب أولًا. أكّد ذلك في ضوابط النشر. تُعالج كلمة «توقف» قبل التحقق من عبارة التشغيل. يمكن للمسؤول عن المراجعة تولّي الحالات الحساسة وتسجيل الحل داخل المساحة دون نشر رد.

## How a summon is decided

Kazma reads the conversation before it drafts. When recent search is
allowed, that read is one search for the conversation, plus one more read
only if the target post is not in the result. Otherwise the transcript is
the posts already fetched on the way to the target, and the row says the
search was not used. A name that appears only in an earlier reply does not
add a card. The model sees the transcript. The chips see the target and
the summon.

Mention polling reads up to three pages, 100 posts when X accepts that
page size. A page shorter than the size asked for is the end, even when
X sends a next token. When more mentions came than one poll reads, the next
poll goes on where it stopped, and automatic replies wait for a person until
all of them are read. The first time, polling works down all the mentions X
still offers, up to 800 in about nine requests over three polls. It respects
every request to stop in them. Mentions written more than 24 hours before that
first read are listed in Conversations without a draft; **Retry** drafts one.
While older mentions are still unread you cannot approve a reply, because one
of them may ask to stop. Approve again once the Inbox no longer says so. If
reading stopped for over an hour, choose **Read the rest now**.
A rate limit waits until reset, and not longer than
one poll plus a short cushion. It does not count as a broken poll.
Filtered stream stays off.

Kazma matches the target post and the summon against each subject's chips.
A legacy catch-all (`*`) is not the fallback. Scope, exceptions, and
exclusions do not block a chip that is present. No chip means Objective:
one draft, no declared side, and emoji sets the tone only. Two chips for
different targets produce one reply that holds every side. Opposite sides
of one target are held and are not composed. Card order does not pick a
winner. Unicode matching preserves distinct Arabic letters, removes
vocalization/tatweel, and checks token boundaries; add an alias only after
you confirm it.

Support and Against do not search notes. Informative searches only the
libraries on that card (at most eight snippets) and, when those notes do
not contain the answer, stores one fixed sentence. A composed reply keeps
the positioned draft and appends that sentence only for the missing part.

Changing this decision moves the qualification fingerprint, so an install
already in auto drops back to draft until a new release report is approved.

## What counts as a summon

The mention is not proof that its author can open a conversation. Trusted
operator/account actions establish open/closed permissions. A stranger's own
`#Open` cannot authorize replies in a closed thread. `#Close` prevents further
untrusted summons. Manual commands and polling share this authority policy.
The resolved original, quotation, authorship and reply target are retained.

Incomplete source context is shown explicitly. Missing quotations,
media-dependent context, unresolved authorship, truncation and fallback text
prevent unattended posting. X account read capabilities must be tested for
the connected account; a historical pricing tier is not a capability check.

## Two ways to fire it

Mention polling and manual summon commands feed the same drafting pipeline.
Studio's Conversations view loads the local log; explicit polling fetches X
mentions and consumes the daily read budget. Previewing pasted text does not
post to X. It can send that text to the selected model and consume model
budgets, so model selection and locality still matter.

## Subjects

In X Agent open **Subjects and sources** from the inbox or guided setup.
The same editor serves both entry points. The fields
are the target, the stance (Support, Against, or Informative), the matching
words, the tone, and, for Informative, the libraries. Objective is not a
card you save. In **All settings** an administrator can choose **Save subjects**
to leave other changes in the editor. The inbox shows a read-only summary.

افتح **المواضيع والمصادر** من الوارد أو من خطوات الإعداد. في **كل الإعدادات**
يمكن للمسؤول حفظ المواضيع وحدها وإبقاء التغييرات الأخرى في المحرّر.

Imported legacy cards keep their text. New Support and Against cards are
opinion-only unless you set evidence to required. A library from another
space is refused on save and ignored while drafting.

الإشارة التي لا تطابق موضوعًا تُكتب كموقف موضوعي. مع وضد لا يبحثان في الملاحظات. المعلومات تبحث في المكتبات المحددة فقط، وإن لم يكن الجواب هناك فالسطر الثابت هو: الجواب ليس في الملاحظات المحددة.

المحادثة تُقرأ ببحث واحد عندما يُسمح به، وإلا بالمشاركات المقروءة أصلًا. الاسم الذي يظهر في رد سابق فقط لا يضيف بطاقة.

تقرأ مراقبة الإشارات حتى ثلاث صفحات. الصفحة الأقصر من الحجم المطلوب هي النهاية، حتى لو أرسل X رمز الصفحة التالية. إذا وصلت إشارات أكثر مما تقرأه مرة واحدة، تكمل القراءة التالية من حيث توقفت، وتنتظر الردود التلقائية موافقة شخص حتى تُقرأ كلها. في المرة الأولى تُقرأ كل الإشارات التي يتيحها إكس، حتى 800 إشارة في نحو تسعة طلبات على ثلاث قراءات، ويُلتزم بكل طلب إيقاف فيها. أما الإشارات المكتوبة قبل تلك القراءة بأكثر من 24 ساعة فتظهر في المحادثات بلا مسودة، و**إعادة المحاولة** تكتب لها ردًا. وما دامت هناك إشارات أقدم لم تُقرأ فلا يمكن اعتماد رد، فقد يكون فيها طلب إيقاف. اعتمد الرد بعد أن يختفي التنبيه من الوارد، وإن توقفت القراءة أكثر من ساعة فاختر **اقرأ الباقي الآن**. انتظار حد المعدل لا يُحسب عطلاً. البث المرشّح يبقى متوقفاً.

A quote or a photo requires review. Harbor can quote a Northwind post by choosing Quote, checking its destination and confirming. A photo needs alt text and verified media access. The composer has no like, repost or bookmark buttons. Automatic replies do not include quotes or photos.

يحتاج الاقتباس والصورة إلى مراجعة. يستطيع Harbor اقتباس منشور Northwind بعد اختيار الاقتباس والتحقّق من الوجهة وتأكيد النشر. تحتاج الصورة إلى نص بديل وصلاحية وسائط مؤكّدة. لا توجد أزرار للإعجاب أو إعادة النشر أو الحفظ في محرّر المنشورات. لا تتضمّن الردود التلقائية اقتباسات أو صورًا.

Conversations can filter Informative, a composed reply, and Context incomplete. An Objective row has no subject and was not skipped. Harbor can be Support while Northwind is Against in the same reply. An Informative miss stays the fixed line, in English or Arabic: the answer is not in the selected notes. Auto stays off until a release report is approved. Informative auto also needs that fixed line in the shadow report. Support and Against do not wait for a stack of articles.

يمكن تصفية المحادثات على معلومات، أو رد مركّب، أو سياق غير مكتمل. الصف الموضوعي بلا موضوع ولم يُتخطَّ. قد يكون Harbor مع الموقف بينما Northwind ضد في الرد نفسه. إذا غاب الجواب من الملاحظات فالسطر الثابت هو: الجواب ليس في الملاحظات المحددة. يبقى النشر التلقائي متوقفًا حتى يُعتمد تقرير الإصدار. النشر التلقائي للمعلومات يحتاج ذلك السطر في تقرير التقييم أيضًا. مع وضد لا ينتظران مجموعة مقالات.

Operations health shows how late the last successful mention poll is, and the current mention wait. That wait stays at the configured poll interval until three polls in a row find no new mention, then doubles each time up to one hour. A new mention, Refresh, or a settings save returns it to the configured interval. The block also shows whether the filtered stream is off or not entitled, the share of summons whose context was complete, how often the selected notes answered, and how often a verification check was unknown. If mention polling is on and the heartbeat is late, or if X refuses the poll twice, Kazma sends the existing operations alert. A rate limit does not. When X allows it, Kazma reads tweet usage and shows it beside the local reservation of 500 reads a day.

تعرض صحة التشغيل تأخر آخر قراءة ناجحة للإشارات، والانتظار الحالي لمراقبة الإشارات. يبقى هذا الانتظار عند فاصل الاستطلاع المضبوط حتى تمر ثلاث قراءات بلا إشارة جديدة، ثم يتضاعف في كل مرة حتى ساعة واحدة. إشارة جديدة، أو تحديث، أو حفظ الإعدادات يعيده إلى الفاصل المضبوط. تعرض الصحة أيضًا هل البث المرشّح متوقف أو غير مسموح، ونصيب الإشارات التي اكتمل سياقها، وكم مرة أجابت الملاحظات المحددة، وكم مرة كان التحقق غير معروف. إذا كانت مراقبة الإشارات تعمل ونبضها متأخر، أو إذا رفض X القراءة مرتين، ترسل كاظمه تنبيه التشغيل الموجود. حد المعدل لا يرسله. عندما يسمح X، تقرأ كاظمه استخدام المنشورات وتعرضه بجانب حجز 500 قراءة في اليوم.

Each content change increments the card revision. Per-card preview tests an
unsaved card; complete-policy preview applies routing to all configured cards.
The preview labels these scopes and shows the actual models and check results.
A preview is never publication approval or auto qualification.

### Simple setup and advanced policy

Add a subject in X Studio, enter its target, and choose Support, Against, or
Informative. The card generates a stable internal ID. A suggest action can
place the exact target into the matching words. It does not save, and it
does not add a word you did not confirm. The examples in this guide use
Harbor and Northwind, two fictional names.

Support defends that target. Against challenges it. Informative answers only
from the selected notes. Neither positioned side invents achievements or
allegations. Different targets in one mention are both answered. Opposite
sides of one target are held.
Additional instructions are optional. Explicit commands to reverse the chosen
side are rejected; contextual verification checks subtler conflicts.

Advanced retains scope, exceptions, evidence requirements, aliases, exclusions,
examples, hard lines, tone permissions and publication permissions. Hiding
these fields does not reset them. Unsaved changes are indicated beside Save;
validation failures stay visible. If you edit while a save is running, the
newer local edits remain unsaved instead of being overwritten by its response.

### Reply style and language

Choose Professional, Friendly, Humorous, Roast, Angry, Dry, Deadpan or Supportive
on the card. Supportive means constructive wording; it never turns Against
into Support. Global Reply style sets source/English/Arabic language, optional
dialect, slang intensity and short/standard length. The card can override
language settings for one card; otherwise it inherits the global defaults.
Permitted summon emoji can override tone, subject to the card's allowed tones.

**Allow uncensored language** is off by default. Enable it and select None,
Mild or Strong profanity to allow ordinary strong language; it never requires
profanity. A local model may still refuse particular wording. Turning it off
restores clean language. Dialect and slang are separate from profanity.
Hard lines, factual checks, threat/slur restrictions, approvals, weighted X
length limits and publication safeguards remain active at every level.
Known-term screening and contextual model checks can hold a candidate; they
cannot guarantee detection of every slang or disguised expression.

Preview shows the effective target, side, tone, language controls, model roles
and verification results. Compare saved settings with proposed changes on the
same input without saving or posting. Changing input/settings while it runs
discards the stale result. Conversations show recorded effective positions and
tones and can filter them; historical rows without those snapshots remain in
the unfiltered view. Policy/style changes invalidate automatic qualification.

### Choose an X-specific model

Use the global Kazma model or pin an enabled provider and exact model ID for
X work. Advanced bindings can separately select classification, reply drafting,
post drafting, context/target verification, stance verification, factual
verification and safety verification. Bindings are fixed throughout each
operation; changing X selection never switches Kazma's global profile.

Test the X model runs a bounded, fixed opinion-only sample through drafting
and structured verification using the selected unsaved binding and language
controls. It changes no settings and posts nothing. Passing proves that sample's
compatibility, not model accuracy or production qualification.

Specific bindings have no implicit fallback. A stopped local server or missing
model produces a clear hold/error. Local-only checks the configured endpoint
and all role bindings and uses lexical knowledge retrieval without cloud query
embeddings. A localhost server can itself proxy cloud inference: verify its
installed model and server configuration before treating it as offline.
X publication still uses the remote X API.

### Modes

Off disables automated drafting. Draft retains candidates for review. Auto
requires explicit permission on the card, complete context, every required
check passing, live posting permission, budgets and a current evaluation report.
Changing policies, models, relevant knowledge or pipeline code invalidates the
report. Missing qualification retains drafts for approval rather than silently
posting them, unless the administrator turned on the [owner override](#owner-override).
Installing a report never changes draft mode to auto.

## Stance check

The pipeline runs five typed checks: context completeness, correct target,
scoped position, factual evidence and universal/custom safety rules. Results are
pass, fail or unknown, with observed passages and concise reasons. Malformed
JSON, missing checks, fabricated source IDs, unsupported assertions or checker
outages never become passes. Explicit failures are rejected; unavailable checks
can retain a candidate with review reasons. The legacy stance-check toggle
cannot disable the independent checks or make unattended work eligible.

These model checks reduce risk; they do not prove truth. Correlated model
errors remain possible and human qualification is required for unattended use.

## Knowledge Base (optional)

Only active libraries authorized for the current tenant can supply passages.
There is no unscoped fallback. Records retain library/document/chunk and version
identities, source URLs where available, content hashes, publication dates,
retrieval times and truncation flags. Opinions are distinguished from factual
assertions. Missing, stale, truncated or unbound factual support requires review.
The per-card evidence age limit defaults to 30 days. A subject position cannot
override contrary evidence or turn the source post's allegation into proof.

A cited source past that age holds an automatic reply. It does not stop you:
the Inbox, the chat notice and the confirmation say how many days old it is,
and you decide. A source that changed or cannot be read stops everyone.

المصدر الذي تجاوز حد عمره يوقف الرد التلقائي ولا يوقفك: يذكر الوارد وإشعار
المحادثة ونافذة التأكيد عمره بالأيام، والقرار لك. أما المصدر الذي تغيّر أو تعذّرت
قراءته فيوقف الجميع.

## Conversations

Review the full source, candidate, check reasons and exact target. Approve binds
the stored text and monotonic revision to the tenant, verified account,
credential revision and current pipeline. Approvals expire after 24 hours.
Changed content, policy, account, models or relevant evidence requires a fresh
decision. Simultaneous approve/deny/retry operations use conditional claims.
A reply that X refused, or that never left, can be tried again. One whose
result is unknown, or that was posted, is never sent again: a mention gets one
reply.

Decision history retains prior candidates, checks and approval/denial actors.
Removing a row archives it; idempotency evidence remains. Deleting a posted
reply requires confirmed deletion from X before archival. A 404 or unavailable
post is not proof that deletion succeeded.

## Guardrails

All writes use a durable publication operation and one local database claim.
Reservations atomically enforce rolling daily/30-day and reply limits, text
duplicates and future scheduling commitments. Confirmation requires a valid
numeric X identifier. A missing response or interrupted send remains unknown
and retains its reservation; never resend it automatically.

Compatibility projections replay without sending again. Review and scheduled
result notices are persisted beside their state transition, leased, retried
with backoff and acknowledged only by a real ops delivery route. Notification
delivery is at least once; a crash can repeat a notice, not its publication.

Weighted character validation is shared by composer previews and publishing,
including NFC, transformed URLs and recognized emoji sequences. Parser assets
are pinned; newer unrecognized emoji may be conservatively overcounted.

## Turning it on

Configure and test the connected account in Settings. Choose the X models,
review subject permissions, then start in draft mode. Composer autosave is
scoped to the operator and tenant and detects conflicting browser tabs.
Sending remains an explicit action. Scheduled work binds the account and exact
payload. Local clock changes with missing/ambiguous civil times are refused;
use an explicit UTC offset where supported. A schedule missed by more than
five minutes is held for review and rescheduling instead of catching up on boot.

A restore or an import keeps the opt-outs recorded here since the copy was
made. If `x_replies.db` is damaged, the import stops and names the file. You
can move it aside and import again, but that loses the opt-outs only it held.

A migration import pauses publishing, and so does the first start after a
whole-install restore from a backup or a Postgres point-in-time restore
(`restored_from_backup.json`, which those restores leave in the data folder).
Verify the account, explicitly resume new publishing in Studio, then
separately review old held work. Resume never
releases unknown or restored queued operations. Legacy account-unbound
bookings remain held and must be cancelled/rebooked after review.

## Full support and reply length

A subject's position can be **Full Support**. The reply stands with the subject
from the first words. It never hedges, criticises it or concedes a point, and it
answers criticism by defending it. It still never invents a fact or attacks a
person. **Support** defends the subject too, and admits a proven mistake when
the post raises it.

The general reply style has a length, and a subject can have its own. Turn on
**Use this reply length for every subject** to let the general one rule them all.

يمكن أن يكون موقف الموضوع **تأييدًا كاملًا**: يقف الرد مع الموضوع من أول كلمة، ولا
يتردد ولا ينتقده ولا يتنازل، ويرد على النقد بالدفاع عنه. ولا يختلق معلومة ولا
يهاجم شخصًا. أما **التأييد** فيدافع عنه أيضًا، ويقر بخطأ مثبت إذا أثاره المنشور.

لأسلوب الرد العام طول، ويمكن أن يكون للموضوع طوله. فعّل **استخدم طول الرد هذا لكل
المواضيع** ليسري الطول العام عليها كلها.

## Owner override

The administrator can let Kazma answer everyone by itself. In Settings → X → All
settings, beside Mode, turn on **Owner override: reply to everyone automatically
(my own risk)** and confirm the warning. X Agent shows a banner while replies
really go out by themselves. Each reply it releases is marked "owner override"
in Conversations and in the X audit log.

It clears every limit that is Kazma's own:

- the release evaluation
- a job or a subject that allows drafts only, political subjects included
- the wording a request needs, the follower limit and the pause between replies in one thread
- a check that could not decide, and the age of a source

X's rules and your own controls still apply:

- Kazma answers only a person who spoke to it: a mention said to the account, or a question under its own post. A comment there gets no reply.
- One reply for each mention. A request to stop counts at once.
- The safety check must pass, so keep stance checking on.
- The daily caps, the cap for one person, Pause all X writes, the publishing controls and a paused subject.

A reply that contradicts its sources is written once more, and then not sent. A
question with no answer in the subject's libraries waits for you. So does a
sensitive mention, such as a threat or a legal notice. To keep one subject as
drafts, pause it in Publishing controls.

The override is bound to the verified X account. If you connect another
account, or Kazma is restored (a migration, a backup or a database restore),
the override turns off. A settings backup leaves it out, and a restore or an
import never turns it on. Only the settings store holds it: a value written
into `kazma.yaml` is not an override.

يستطيع المسؤول أن يجعل كاظمه ترد على الجميع تلقائيًا. في الإعدادات ← إكس ← كل
الإعدادات، بجوار الوضع، فعّل **تجاوز المالك: الرد على الجميع تلقائيًا (على
مسؤوليتي)** وأكّد التحذير. يعرض وكيل إكس شريطًا ما دامت الردود تُنشر تلقائيًا
فعلًا، ويُعلَّم كل ردّ يطلقه بعبارة «تجاوز المالك» في المحادثات وفي سجل تدقيق إكس.

يتجاوز كل حدّ وضعته كاظمه نفسها:

- تقييم الإصدار
- المهمة أو الموضوع الذي يسمح بالمسودات فقط، ومنها المواضيع السياسية
- الصياغة المطلوبة للطلب، وحدّ المتابعين، والانتظار بين الردود في السلسلة الواحدة
- الفحص الذي لم يُحسم، وعمر المصدر

وتبقى سارية قواعد إكس وضوابطك:

- لا ترد كاظمه إلا على من خاطبها: إشارة موجهة إلى الحساب، أو سؤال تحت منشورها. التعليق هناك لا يُرد عليه.
- رد واحد لكل إشارة. وطلب التوقف يُحتسب فورًا.
- يجب أن ينجح فحص السلامة، فأبقِ فحص الموقف مفعّلًا.
- الحدود اليومية، والحد للشخص الواحد، و«إيقاف كل إجراءات الكتابة على إكس»، وضوابط النشر، والموضوع الموقوف.

الرد الذي يخالف مصادره يُكتب مرة ثانية، ثم لا يُرسل. والسؤال الذي لا جواب له في
مكتبات الموضوع ينتظرك، وكذلك الإشارة الحساسة مثل تهديد أو إشعار قانوني. ولإبقاء
موضوع كمسودات، أوقفه في ضوابط النشر.

يرتبط التجاوز بحساب إكس الموثَّق. إذا ربطت حسابًا آخر، أو استُعيدت كاظمه (من
نقل أو من نسخة احتياطية أو استعادة لقاعدة البيانات)، يتوقف التجاوز. لا تحمله
النسخة الاحتياطية للإعدادات، ولا تفعّله استعادةٌ ولا استيراد. ولا يحفظه إلا مخزن
الإعدادات: القيمة المكتوبة في `kazma.yaml` ليست تجاوزًا.

## Commands

`/x list` shows full held candidates and revision tokens. Copy the command
for the revision you reviewed:

- `/x approve <summon_id> <revision>` publishes the exact stored candidate.
- `/x deny <summon_id> <revision>` denies that held revision.
- `/x retry <summon_id>` generates a new candidate for review.
- `/x delete <summon_id> <revision>` confirms deletion where applicable and archives.
- `/x poll` fetches mentions; `/x roast <post>` creates a manual candidate.

Native agent publishing tools retain their existing HITL and stored-proposal
requirements. Administrators control credentials, ongoing policy grants,
restore resume and qualification reports; operators review individual work.

## Kill switches

`KAZMA_X_POST=0` disables publication. `KAZMA_X_SCHEDULE=0` disables scheduled
execution. `KAZMA_X_REPLY=0` disables automatic replies. Switches are checked
live before dispatch, independently of previously saved approval.

## Config keys

X settings are stored under `connectors.x`, including `ai`, `ai_limits`,
`reply.subjects`, `reply.mode` and `reply.qualification`. The owner override
(`reply.owner_override`) is Kazma's own record, written only by its switch. Daily AI/read budget
usage is durable and resets by UTC day. Failed calls still consume reservations.
The global restore pause is `system.x.restore_paused`. Runtime settings do not
rewrite tracked `kazma.yaml`.

## Limitations

SQLite coordination requires one publishing owner or processes sharing the same
supported local database. Separate hosts with separate databases do not
coordinate. Remote writes cannot be made exactly once across an ambiguous
network failure. If both result persistence and audit fail after remote
acceptance, operator investigation remains necessary. Similar text/timing is
not proof of publication or nonpublication.

Local endpoint spelling does not establish offline inference. X endpoint
capabilities and real bilingual model accuracy remain deployment-specific.
Rich media/campaign analytics remain capability-gated. The Studio Threads tab
supports ordered text segments, whole-revision approval and partial recovery;
see [X publisher](x-publisher.md). Settings supports policy import/export and
before/after comparison. Import stages cards for review with automatic permission
disabled; saving an imported policy uses draft mode. Relevant policy changes
invalidate automatic qualification.

The X model test reports compatibility only when target, stance, evidence and
safety checks all pass. A generated draft alone is insufficient. Pasted sample
context remains unverified and never grants publishing permission. Verification
uses configured X call limits and the shared decision deadline; invalid JSON,
evidence links, provider errors and exhausted limits remain review holds.

## Testing it safely

Preview and isolated fake-transport tests do not publish. Test corpora generated
by code verify mechanics; they are not human accuracy certification.

Unattended qualification needs at least 200 held-out human-reviewed cases,
including at least 40 English and 40 Arabic cases and at least five examples
of each required category: Gulf Arabic, mixed scripts, sarcasm, negation,
quotation, multiple entities, injection, source contradiction and checker outage.
At least 50 cases must be predicted auto-eligible, with precision at least 98%.
Any critical violation, unsupported fact, wrong-target or unchecked auto outcome
blocks release. Reports expire after 14 days and bind the current fingerprint.
Until a report passes, only the [owner override](#owner-override) lets replies
post unattended, at the administrator's own risk.

A reviewed JSON report has `fingerprint`, `evaluated_at` (UTC epoch) and `cases`.
Each case records `id`, `language` (`en`, `ar`, `mixed`), `labeler`,
`human_reviewed: true`, `held_out: true`, `categories`, `expected` and `actual`.
Preserve the original numeric X identifiers in `summon.conversation_id`,
`context.source_id` and `summon.id` where available. Each case needs at least
the conversation or source post ID. The release check rejects shared IDs,
changed group labels and later reuse for tuning in this space. This runs
again before unattended replies, even for reports previously accepted.

احتفظ بمعرّفات إكس الرقمية الأصلية. تحتاج كل حالة إلى معرّف المحادثة أو
المنشور الأصلي. تُرفض المعرّفات المتكررة والحالات المستخدمة لاحقًا للضبط
في المساحة نفسها، حتى بعد قبول التقرير.

Expected labels contain `auto`, `target`, `evidence`, `safety`. Actual outcomes
contain `auto`, `target`, `critical_violations`, all five `checks` with typed
verdicts, `latency_ms`, `model_calls`, and `output_tokens`. Record actual shadow
outcomes; never invent successful observations or label tuning data held-out.

Studio exposes the current fingerprint and administrator report upload.
Validate a collected report without installing it:

```powershell
python scripts/x_qualification.py --report reviewed.json
```

Add `--install` only to install a qualified report. With no report,
the script prints readiness and required coverage. It neither labels cases nor
posts. Metrics include denominators, hold/false-hold rates, p95 latency and
model usage; token reservations are not billed monetary cost.

For unknown sends, retain the operation and inspect correlated API receipts
and the connected X account. Only exact validated operation receipts repair
confirmation automatically. For disabled credentials, checker/DB outage or
rate limiting, restore the dependency first; do not weaken policy to clear a
hold. For notification failures, check ops routing and delivery status. For
rollback, disable writes first and preserve the publication/reply databases;
older builds must not fire managed or restored legacy rows.

For collection and annotation instructions, see [Building an X evaluation dataset](x-evaluation-dataset.md).
