<div align="center">

  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/KazmaAI/kazma/main/kazma-ui/kazma_ui/static/img/kazma-logo-dark-theme.png">
    <img src="https://raw.githubusercontent.com/KazmaAI/kazma/main/kazma-ui/kazma_ui/static/img/kazma-logo.png" alt="كاظمه" height="90">
  </picture>

  # كاظمه

  <!-- kazma-heading:ar (docs/brand/heading.json) -->
  **وكيل ذكاء اصطناعي مفتوح المصدر وذاتي الاستضافة؛ يتذكّرك ويستأذنك قبل التنفيذ. عربي وإنجليزي على حدٍّ سواء. أي نموذج. عبر الويب وواتساب وتيليجرام وديسكورد وسلاك.**

  يبحث ويكتب ويبرمج. يدير بريدك وتقويمك، ويكتب منشوراتك على X ويجدولها
  وينشرها. بالعربية أو الإنجليزية أو بالاثنتين معًا. استخدم أي نموذج، حتى
  المحلي؛ محادثاتك وذاكرتك تبقى في تثبيتك، وحين يفشل شيء تقول لك كاظمه ذلك
  صراحةً بدل أن تختلق جوابًا.

  <p>
    <a href="https://github.com/KazmaAI/kazma/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/KazmaAI/kazma/ci.yml?branch=main&style=flat-square&label=CI&logo=githubactions&logoColor=white" alt="حالة CI"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="رخصة MIT"></a>
    <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.11%20%E2%80%93%203.14-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python من 3.11 إلى 3.14"></a>
    <a href="https://kazma.ai/ar/docs/security/prompt-injection/"><img src="https://img.shields.io/badge/Prompt_injection-measured-EF4444.svg?style=flat-square" alt="حقن التعليمات مقيس"></a>
    <a href="https://www.bestpractices.dev/projects/16743"><img src="https://img.shields.io/cii/level/16743?style=flat-square&label=OpenSSF%20Best%20Practices" alt="ممارسات OpenSSF الفضلى"></a>
    <a href="https://scorecard.dev/viewer/?uri=github.com/KazmaAI/kazma"><img src="https://img.shields.io/ossf-scorecard/github.com/KazmaAI/kazma?style=flat-square&label=OpenSSF%20Scorecard" alt="بطاقة تقييم OpenSSF"></a>
    <a href="https://app.codecov.io/gh/KazmaAI/kazma"><img src="https://img.shields.io/codecov/c/github/KazmaAI/kazma?style=flat-square&label=Coverage&logo=codecov&logoColor=white" alt="تغطية الاختبارات"></a>
    <a href="https://kazma.ai/ar/"><img src="https://img.shields.io/badge/Website-kazma.ai-06B6D4.svg?style=flat-square" alt="الموقع"></a>
  </p>

  <b><a href="#البدء-السريع">التثبيت</a></b> ·
  <b><a href="https://kazma.ai/ar/docs/">التوثيق</a></b> ·
  <b><a href="#ما-تحصل-عليه">الميزات</a></b> ·
  <b><a href="#الأمان-بالأرقام">الأمان</a></b> ·
  <b><a href="README.md">English</a></b>

</div>

<p align="center">
  <img src="docs/screenshots/chat-ar.png" alt="المحادثة في كاظمه بالعربية: إجابة مع الذاكرة التي استخدمتها والخطوات التي اتخذتها" width="100%">
</p>

---

## البدء السريع

**تحتاج إلى:** Git ونموذج واحد (ويثبّت سكربت الإعداد Python من 3.11 إلى 3.14
عبر uv إن لم يكن موجودًا): مفتاح API من مزوّد (OpenAI أو Anthropic أو Google أو DeepSeek أو
OpenRouter و[غيرها](https://kazma.ai/ar/docs/configuration/))، أو نموذج يعمل
محليًا في Ollama أو LM Studio.

### 1. سكربت الإعداد (موصى به)

**على Linux أو macOS أو WSL**

```bash
git clone https://github.com/KazmaAI/kazma.git
cd kazma
./setup.sh
```

**على Windows (PowerShell أو موجّه الأوامر)**

```powershell
git clone https://github.com/KazmaAI/kazma.git
cd kazma
.\setup.cmd
```

يشغّل `setup.cmd` الملف `setup.ps1` نيابةً عنك: نسخة Windows الجديدة ترفض
تشغيل سكربتات PowerShell، و`setup.cmd` يتجاوز ذلك لهذا التشغيل وحده دون أن
يغيّر أي إعداد.

يثبّت الإعداد كاظمه خدمةً، وحين تجيب يفتح دليل الإعداد على
**http://127.0.0.1:9090/setup**. يربط الدليل نموذج الذكاء الاصطناعي: مزوّدًا
سحابيًا بمفتاح API الخاص به (يعرض نماذج المزوّد ويرسل إلى النموذج الذي تختاره
رسالة اختبار)، أو Ollama أو LM Studio على هذا الجهاز، ثم يعرض الإضافات
الاختيارية. وبعدها تصبح كاظمه جاهزة للحديث. وإن لم تختر الخدمة (في المخصّص) فشغّل كاظمه بنفسك:
`.venv/bin/kazma serve` (وعلى Windows: `.venv\Scripts\kazma serve`).

يثبّت السكربت [`uv`](https://docs.astral.sh/uv/) إن لم يكن موجودًا (ومعه
Python إن لم يكن على الجهاز)، ثم يسأل كيف تُثبَّت كاظمه: **السريع** (الافتراضي:
الأجزاء اليومية، ومعها البحث الخاص على الويب ورسم الذاكرة البياني Neo4j على
محرّك حاويات كاظمه في Windows وLinux)، أو **الكامل** (كل الأجزاء، ومنها PostgreSQL)،
أو **المخصّص** (قائمة تختار منها، ويقول كل جزء ما تفقده كاظمه من دونه). يفحص
كل شيء أولًا، ويعرض خطة واحدة، ويسأل مرة واحدة، ويسجّل ما فعله، فإذا شغّلته
مرة أخرى أكمل من حيث توقف. الأجزاء:
[البدء السريع](https://kazma.ai/ar/docs/quickstart/).

### 2. Docker Compose

```bash
git clone https://github.com/KazmaAI/kazma.git
cd kazma
cp .env.example .env
docker compose up -d --build
```

قبل التشغيل، ضع في `.env` قيمةً لـ `KAZMA_SECRET` (ولّدها بـ
`openssl rand -hex 32`) ومفتاح مزوّد. تجيب كاظمه على
**http://localhost:9090** (غيّر `HOST_PORT` لاستخدام منفذ آخر). ملاحظات
الإنتاج وPostgres وKubernetes في [النشر](https://kazma.ai/ar/docs/deployment/).

<details>
<summary><b>3. التثبيت اليدوي (uv أو pip)</b></summary>

```bash
# uv
uv venv --python 3.13
uv sync --inexact --extra rag --extra dev --extra tui --extra postgres     # or: uv sync --all-extras

# pip — Linux / macOS / WSL
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[rag,dev,tui]"

# pip — Windows PowerShell
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[rag,dev,tui]"
```

التثبيت العادي `pip install -e .` يشمل بالفعل الوكيل وواجهة الويب والواجهة
الطرفية وبوابات تطبيقات المحادثة والسرب، والحزمة الإضافية `rag` تضيف ذاكرة
المتجهات. لا توجد حزمة إضافية باسم `[cli]`، فأمر `kazma-cli` مضمّن في الحزمة.
تُثبَّت كاظمه من هذا المستودع، وأسماؤها على PyPI محجوزة ولا تحمل أي شيفرة.

</details>

### طرق أخرى للوصول

```bash
kazma ask "ما الملفات التي تبني رسم المشرف؟"   # إجابة واحدة تُبثّ في الطرفية
kazma-tui                                       # الواجهة الطرفية
```

<div dir="rtl">

| الصفحة | العنوان |
|---|---|
| المحادثة | `http://127.0.0.1:9090/` |
| لوحة التحكم | `http://127.0.0.1:9090/dashboard` |
| بيئة التطوير المتكاملة | `http://127.0.0.1:9090/ide` |
| الذاكرة | `http://127.0.0.1:9090/memory` |
| المستندات | `http://127.0.0.1:9090/documents` |

</div>

للوصول إلى كاظمه من WhatsApp أو Telegram أو Discord أو Slack، أضف رمز البوت في
**الإعدادات ← المحوّلات والمسارات** (ويستخدم WhatsApp تطبيقك ورقمك على Meta)،
وزر **اختبار** هناك يخبرك بما يعمل وما ينقص. انظر
[البوابات والمنصات](https://kazma.ai/ar/docs/gateways-and-platforms/).

وتُثبَّت كاظمه كذلك تطبيقًا على حاسوبك أو هاتفك، في نافذتها الخاصة، من زر
التثبيت في المتصفح.

### التحديث

أمر واحد، من مجلد التثبيت، بمفسّر Python الخاص بالتثبيت
(`.venv\Scripts\python.exe` على Windows، و`.venv/bin/python` في غيره، أو
`python` والبيئة الافتراضية مفعّلة):

```bash
python -m kazma_cli update
```

يسحب الأمر الفرع `main` (ويحفظ تعديلاتك المحلية جانبًا ثم يعيدها)، ويثبّت
إصدارات الحزم التي تطلبها الشيفرة الجديدة، ويُبقي إضافاتك الاختيارية. وفي
التثبيت الذي يشرف عليه الحارس ينتظر حتى لا تبقى محادثة قيد التنفيذ، ثم يوقف
الخادم، ويثبّت، ويعيد تشغيله. أضف `-y` لتخطي سؤاله.

ثم، عند الحاجة فقط:

| متى | ماذا تشغّل |
|---|---|
| سحبتَ بـ `git pull` بنفسك، أو أخبرتك كاظمه أن حزمها متأخرة (التنبيه `install.requirements_unmet`) | `python -m kazma_cli update --reinstall -y` (الحزم فقط، دون git) |
| المستندات تعمل بملف الحاويات (الإعدادات ← المستندات) | `python scripts/document_worker_image.py build` |

تجنّب ما يلي، فكلٌّ منها يُفسد التثبيت:

- **أمر `uv sync` وحده** على كاظمه مثبّتة. إنه يطابق البيئة مع الإضافات التي
  تسمّيها ويحذف كل حزمة سواها، ومنها الإضافات الاختيارية. التحديث لا يشغّله
  أبدًا. إن استخدمت uv بنفسك فسمِّ إضافاتك وأضف `--inexact`:
  `uv sync --inexact --extra rag --extra tui`.
- **الأمر `kazma update` على Windows.** فـ `kazma.exe` العامل لا يستطيع
  استبدال نفسه؛ يرفض ويذكر الأمر أعلاه.
- **تثبيت كاظمه من PyPI باسمها.** أسماء كاظمه هناك محجوزة ولا شيفرة فيها؛
  تُثبَّت كاظمه من هذا المستودع.

يثبّت التحديث الإصدارات التي يطلبها ملف `pyproject.toml` الخاص بكاظمه (ترتفع
حدودها الدنيا حين يصدر إصلاح أمني)، ولا يرقّي كل حزمة إلى أحدث إصدار لها.
انظر [تحديث كاظمه](https://kazma.ai/ar/docs/ops/kazma-update/).

<details>
<summary><b>التشغيل كخدمة (الحارس)</b></summary>

على جهاز يشرف فيه الحارس `KazmaAgent` على الخادم (مهمة مجدولة في Windows، أو
systemd، أو launchd)، طبّق `git pull` بأمر واحد بدل إيقاف `python` يدويًا، فالحارس
سيقاوم ذلك:

```bash
.venv/bin/python scripts/service/kazma_guard.py --reload   # Windows: .venv\Scripts\python.exe
.venv/bin/python scripts/service/kazma_guard.py --status
```

الحارس هو [`scripts/service/kazma_guard.py`](scripts/service/kazma_guard.py).
ينتظر `--reload` ظهور `Kazma is up. build …`، ويبلّغ `--status` عن
`supervision : active` و`server : healthy (ready)`. لتثبيت الحارس:
`python scripts/service/kazma_guard.py --install`. وعلى Windows شغّل كاظمه عبر
`kazma serve` أو الحارس، لا عبر `python -m uvicorn`. متى يعيد الحارس التشغيل
ومتى يتجاوز العطل: [النشر §6](https://kazma.ai/ar/docs/deployment/).

</details>

خطوة بخطوة، مع الإعداد وحل المشكلات: [البدء السريع](https://kazma.ai/ar/docs/quickstart/).

---

## ما تحصل عليه

**موافقة قبل الخطوات الخطرة.** كتابة الملفات وتشغيل الأوامر وإرسال الرسائل
والنشر كلها تنتظر موافقتك، على كل واجهة، من سجل موافقات واحد، فكل موافقة تسمّي
السؤال الذي تجيب عنه. وأي أداة لم يصنّفها أحد تُحجز افتراضيًا. وقبل أي أثر
دائم، كتذكير أو تغيير في الإعداد، تتحقق طبقة الالتزام منه مقابل ما أخبرت به
كاظمه، فلا يستطيع النموذج أن يستبدل كلامك بتخمين.
← [الأمان والسلامة](https://kazma.ai/ar/docs/security-and-safety/)

**ذاكرة تراها وتصحّحها.** تحفظ الحقائق متى قيلت ومتى كانت صحيحة. لا تصل
ذكرى إلى النموذج إلا إذا تجاوزت عتبةً مقيسة، وكل إجابة تُظهر الذاكرة التي
استخدمتها. اكتب نص **«عني»** الذي تقرؤه كل إجابة، وأحضر سجلّك من تصدير ChatGPT
أو Claude، وانسَ ذكرى أو محادثة كاملة أو كل ما يذكر أمرًا ما، وأبقِ محادثة
خارج الذاكرة، وصدّر كل شيء. وللمحادثات الطويلة ملخّصات أسبوعية لمواضيعها.
← [الذاكرة](https://kazma.ai/ar/docs/memory-and-rag/)

**وكيل واحد في كل القنوات.** واجهة الويب والواجهة الطرفية وأمر `kazma`
وWhatsApp وTelegram وDiscord وSlack كلها تتحدث إلى الوكيل نفسه. وفي تطبيقات
المحادثة يقرأ الصور والمستندات والرسائل الصوتية، وتصلك أزرار الموافقة والرفض
داخل المحادثة. يعرض `/sessions` محادثاتك من كل القنوات، ويستأنف `/session`
أيًّا منها حيثما كنت. لكل تطبيق محادثة قائمة سماح خاصة به، ومعرّفات المنصات
تبقى خارج حالة الوكيل.
← [البوابات والمنصات](https://kazma.ai/ar/docs/gateways-and-platforms/)

**البريد والتقويم والتذكيرات.** حسابات Gmail وOutlook وIMAP مع تقويماتها، عدة
حسابات معًا، تسمّيها في المحادثة بالاسم أو بالعنوان. والتذكيرات تصلك في المحادثة
التي طلبتها منها، والأتمتة الجاهزة تبدأ بنقرة: موجز الصباح، وفرز البريد،
وتقرير أسبوعي، وملخّص للأخبار. وإرسال البريد ينتظر موافقتك.
← [البريد والتقويم](https://kazma.ai/ar/docs/email-integration/)

**شيفرتك مع بيئة تطوير على الويب.** ملفات محصورة في مساحة العمل، وgit وفروع
GitHub وطلبات الدمج، وفهرس للشيفرة، ومراجعة للتعديلات مع تراجع لكل جزء منها،
وكلها خلف بوابة الموافقة نفسها. وجّه مهمة قيد التشغيل بـ `/steer`، أو أوقفها
بـ `/abort`، أو أرجع محادثة إلى أي خطوة سابقة أو فرّعها بـ `/replay` و`/fork`.
← [المهارات وMCP والأدوات](https://kazma.ai/ar/docs/skills-mcp-and-tools/)

**المكتبة المعرفية والبحث المعمّق.** مكتبات من مستنداتك وصفحاتك ومواقعك يبحث
فيها الوكيل حين يحتاجها السؤال، أو تُضمّ إلى كل طلب في المكتبات التي تختارها.
والبحث المعمّق خط معالجة متعدد المصادر يحفظ المصادر والتقرير. يبدأ جلب الصفحات
بـ HTTP والاستخراج المحلي، مع Chromium محلي اختياري؛ والخدمات المستضافة تتطلب
سماحًا صريحًا. تعرض المهام الدائمة الأخطاء والاستخدام والرصيد المتاح، وتنبيهات
اكتمال تربط بالنتائج، وتحذيرات انقطاع التقدم وإشعارات استئنافه. يستخدم التخطيط
والكتابة نموذجك المختار؛ قصر الجلب على الجهاز وحده لا يجعلهما يعملان دون سحابة. ← [المكتبة المعرفية](https://kazma.ai/ar/docs/knowledge-base-and-rag/) ·
[البحث على الويب](https://kazma.ai/ar/docs/web-research/)

**إكس عبر الواجهة البرمجية الرسمية.** اكتب منشورات X وجدولها وأدرها في
استوديو إكس، مع الصور وصور GIF والفيديو. وتصل كاظمه كذلك إلى كل عمليات واجهة
X الأخرى: البحث والمتابِعين والإعجابات والقوائم والإشارات المرجعية والرسائل
الخاصة والمساحات وبثوث X الحية. المنشور الذي يكتبه الوكيل ينتظر موافقتك، وكذلك
كل إجراء آخر يتخذه على X، ببطاقة لكل إجراء. وإلى جانب مفاتيح X الأربعة يستطيع
استخدام رمز Bearer الخاص بالتطبيق وتسجيل الدخول بحساب X ‏(OAuth 2.0).
← [ناشر X](https://kazma.ai/ar/docs/x-publisher/)

**تنسيق السرب.** ستة أنماط توزيع (الإرسال، والبث، وخط المعالجة بنقاط تحقق،
والتفرّع مع التصويت، والاستشارة، والتوزيع المشروط)، وعمّال يُنشَؤون من قوالب
عند الحاجة، وأفضل نموذج لكل مهمة، وقاطع دائرة لكل عامل.
← [تنسيق السرب](https://kazma.ai/ar/docs/swarm-orchestration/)

**المستندات.** استلام معزول، وفحوص للسياسات، وClamAV اختياري، وتحليل وOCR في
عمليات فرعية محدودة الموارد، وتحويل وتنقيح وفهرسة في المكتبات المعرفية. وتظهر
المستندات العربية ومختلطة الاتجاه بشكل صحيح، كتلةً كتلة.
← [ذكاء المستندات](https://kazma.ai/ar/docs/document-intelligence/)

**أي نموذج، حتى المحلي.** 35 مزوّدًا في قائمة واحدة (OpenAI وAnthropic
وGemini وAzure OpenAI وAWS Bedrock وDeepSeek وOpenRouter وغيرها)، وأي نقطة
اتصال متوافقة مع OpenAI، ونماذج محلية عبر Ollama وLM Studio، وأدوات أي خادم
MCP. اختر نموذجًا لكل محادثة، وترى تكلفة كل إجابة؛ وقاطع التكلفة يوقف الإنفاق
الجامح، والانتقال إلى نموذج بديل يُعلَن دائمًا.
← [الإعداد](https://kazma.ai/ar/docs/configuration/)

**العربية والإنجليزية على حدٍّ سواء.** واجهة عربية كاملة من اليمين إلى اليسار،
ونص يتبع لغته في أيٍّ من الواجهتين، ومعالجة للهجتين الخليجية والكويتية، وOCR
عربي، وصوت عربي. ← [الميزات العربية والثقافية](https://kazma.ai/ar/docs/arabic-cultural-features/) ·
[الصوت والوسائط](https://kazma.ai/ar/docs/voice-and-media/)

**تدير نفسها.** حارس يعيد التشغيل عند العطل الحقيقي ويتجاوز انقطاع قاعدة
البيانات العابر، ونسخ احتياطية مشفّرة خارج الموقع مع تمرين استعادة يومي، وفحص
صحة عميق، وتقرير أسبوعي بآليات التعافي التي عملت فعلًا.
← [التعافي من الكوارث](https://kazma.ai/ar/docs/ops/disaster-recovery/)

كل شيء في قائمة واحدة مُتحقَّق منها مقابل الشيفرة (بالإنجليزية): [What Kazma does](docs/FEATURES.md).

<div dir="rtl">

| العربية | English |
|---|---|
| ![المحادثة بالعربية](docs/screenshots/chat-ar.png) | ![طلب موافقة في المحادثة](docs/screenshots/approval-ar.png) |

</div>

---

## تنسيق السرب في 30 ثانية

```bash
kazma swarm dispatch auto "راجع أمان الشيفرة واكتب تقريرًا"

kazma swarm worker add researcher --role researcher
kazma swarm worker add coder --role coder
kazma swarm pipeline --workers researcher,coder "ابحث في تدفق رمز الجهاز في OAuth2 ثم نفّذ مزوّدًا له"
kazma swarm fanout --workers researcher,coder --aggregation vote "اختر أفضل فهرس لهذا المخطط"
kazma swarm history
```

مع `auto` تختار كاظمه عاملًا للمهمة، أو تنشئ واحدًا من قوالبها. وتُجمع نتائج
التفرّع بإحدى الطرق: `collect` أو `first_valid` أو `merge_all` أو `vote` أو
`synthesize`. وتعرض **لوحة السرب** على الويب (`/swarm`) عمليات التوزيع الجارية
وحالة العمّال وسجل المهام، وفي الواجهة الطرفية تبويب للسرب. والمحرّك مفعّل في
ملف `kazma.yaml` المرفق:

```yaml
swarm:
  enabled: true
```

---

## كيف تعمل

```mermaid
flowchart RL
    U["الويب · الطرفية · سطر الأوامر<br/>WhatsApp · Telegram · Discord · Slack"] --> S
    S["مشرف LangGraph<br/>يخطط ويستدعي الأدوات ويجيب"]
    S --> H{{"بوابة الموافقة<br/>أنت تقرّر"}}
    S --> C["طبقة الالتزام<br/>تتحقق من النية مقابل الذاكرة"]
    S --> T["الأدوات · خوادم MCP · المهارات<br/>بيئة التطوير، الويب، الأوامر، الخزنة"]
    S --> W["محرّك السرب<br/>أنماط التوزيع، التوسّع التلقائي"]
    S --> M[("الذاكرة<br/>حقائق، محادثات، رسم المعرفة")]
    S --> D["ذكاء المستندات<br/>العزل، OCR، التنقيح"]
    S --> P["مزوّدو النماذج<br/>المتوافقة مع OpenAI، Anthropic، Gemini،<br/>Azure، Bedrock، Ollama، LM Studio"]
```

كل واجهة تشغّل رسم المشرف نفسه. واستدعاء الأداة الخطرة يتوقف عند بوابة
الموافقة في مساراتها الثلاثة كلها: مقاطعة الرسم في المحادثة، وناقل السرب، ونقاط
تحقق خطوط المعالجة. والنص غير الموثوق (صفحات الويب، ونتائج البحث، والمستندات،
والذاكرة المسترجعة، ومخرجات MCP) يصل إلى النموذج داخل سياج يصفه بأنه بيانات لا
تعليمات.

للتعمق:
[الهندسة داخل كاظمه](https://kazma.ai/ar/docs/engineering/) (الآليات التي
تبنيها كاظمه بنفسها، كل منها مع شيفرته والاختبار الذي يثبته: سجل الموافقات،
وطبقة الالتزام، وإيصالات الأفعال، واسترجاع الذاكرة بالدليل، وسياج حقن التعليمات
المقيس، ومراقبة الأعمال، وعزل الشبكة والمستندات، والحارس) ·
[كيف يجري الدور](https://kazma.ai/ar/docs/how-a-turn-works/) (رسالة واحدة
متتبَّعة عبر الشيفرة) ·
[كيف تتعامل كاظمه مع العربية](https://kazma.ai/ar/docs/arabic-engineering/)
(الاتجاه، وتشكيل الحروف، وطيّ البحث، والذاكرة العربية، وقراءة PDF والتعرف الضوئي) ·
[البنية المعمارية](https://kazma.ai/ar/docs/architecture/) ·
[خريطة النظام](https://kazma.ai/ar/docs/reference/architecture-system-map/) ·
[خريطة التشخيص](https://kazma.ai/ar/docs/diagnosis-map/).
والصفحات نفسها في هذا المستودع تحت [`docs/docs/guide/`](docs/docs/guide/).

**التوسّع.** يمكن تشغيل مهام المستندات على عدة نسخ (عبر مطالبات `SKIP LOCKED`
في Postgres)، أما بيانات المستندات الوصفية ومخازن SQLite فتعمل على نسخة واحدة.
وكاظمه مصممة لـ**مشغّل واحد لكل تثبيت**: من يشغّلها يملك السيطرة الكاملة
ويستطيع إيقاف أي حماية، والحمايات تحميك من الوكيل ومن المحتوى غير الموثوق الذي
يقرؤه. انظر [لمن صُمّمت كاظمه](https://kazma.ai/ar/docs/security/threat-model/).

---

## الأمان بالأرقام

تنشر كاظمه قياساتها الأمنية: المنهج، والأرقام، والنتائج التي لا تصبّ في صالحها.

**حقن التعليمات على [AgentDojo](https://agentdojo.spylab.ai)**، وهو معيار عام
بنته مجموعة مستقلة (Debenedetti وآخرون، NeurIPS 2024)، بواقع 996 تشغيلة لكل
شرط، وكل شرط قيس أربع مرات:

<div dir="rtl">

| الشرط | نجاح الهجوم | التصرّف بناءً على الحمولة |
|---|:---:|:---:|
| بلا حماية | 18.1% | 24.1% |
| Spotlighting (فاصل من 4 محارف، من الأدبيات) | 11.6% | 18.6% |
| **سياج كاظمه** (لافتة داخل النص بنحو 800 محرف) | **10.4%** | **14.8%** |

</div>

تسييج مخرجات الأدوات غير الموثوقة **ينجح** (p < 0.001 مقارنةً بغياب الحماية)،
و**لا يمكن تمييزه عن فاصل من أربعة محارف** (p = 0.39). نذكر الأمرين معًا لأن
المراجع يحتاج إلى الثاني. وكل رقم يُعاد اشتقاقه من سجلات التشغيل المحفوظة في
المستودع، دون مفتاح API.

<div dir="rtl">

| | |
|---|---|
| [**حقن التعليمات: الأرقام**](https://kazma.ai/ar/docs/security/prompt-injection/) | القياس كاملًا، والحمولات التي ما زالت تنجح، وإعادة إنتاج مجانية دون اتصال |
| [**نموذج التهديد**](https://kazma.ai/ar/docs/security/threat-model/) | ما يوقفه كل حدّ وما لا يوقفه. الموافقة رضا، لا احتواء |
| [**الثغرات المعروفة**](https://kazma.ai/ar/docs/security/known-gaps/) | أين تقف الأمور: العيوب المفتوحة، وقرارات المالك، والحدود المقبولة، مؤرّخة ومع الأدلة |

</div>

---

## التوثيق

التوثيق الكامل على **[kazma.ai/ar/docs](https://kazma.ai/ar/docs/)** بالعربية،
و[بالإنجليزية](https://kazma.ai/docs/).

<div dir="rtl">

| ابدأ من هنا | شغّلها | افهمها |
|---|---|---|
| [البدء السريع](https://kazma.ai/ar/docs/quickstart/) | [النشر](https://kazma.ai/ar/docs/deployment/) | [البنية المعمارية](https://kazma.ai/ar/docs/architecture/) |
| [الإعداد](https://kazma.ai/ar/docs/configuration/) | [قائمة الإنتاج](https://kazma.ai/ar/docs/production-checklist/) | [الذاكرة](https://kazma.ai/ar/docs/memory-and-rag/) |
| [متغيرات البيئة](https://kazma.ai/ar/docs/environment-variables/) | [التعافي من الكوارث](https://kazma.ai/ar/docs/ops/disaster-recovery/) | [تنسيق السرب](https://kazma.ai/ar/docs/swarm-orchestration/) |
| [البوابات والمنصات](https://kazma.ai/ar/docs/gateways-and-platforms/) | [تحديث كاظمه](https://kazma.ai/ar/docs/ops/kazma-update/) | [الأمان والسلامة](https://kazma.ai/ar/docs/security-and-safety/) |
| [أوامر الشرطة المائلة](https://kazma.ai/ar/docs/slash-commands/) | [خريطة التشخيص](https://kazma.ai/ar/docs/diagnosis-map/) | [الجديد في كاظمه](https://kazma.ai/ar/docs/recent-features/) |
| [ما هي كاظمه](https://kazma.ai/ar/docs/what-is-kazma/) | [الأعمال الجارية](https://kazma.ai/ar/docs/running-work/) | [الهندسة داخل كاظمه](https://kazma.ai/ar/docs/engineering/) |
| [كيف يجري الدور](https://kazma.ai/ar/docs/how-a-turn-works/) | [الحارس](scripts/service/kazma_guard.py) | [كيف تتعامل كاظمه مع العربية](https://kazma.ai/ar/docs/arabic-engineering/) |

</div>

---

## هيكل المستودع

<div dir="rtl">

| الحزمة | المسار | ما تحتويه |
|---|---|---|
| **`kazma-core`** | [`kazma-core/`](kazma-core/) | مشغّل الوكيل، ومزوّدو النماذج، ومحرّك السرب، والذاكرة، وخلفية بيئة التطوير، وخدمات الأمان والمستندات |
| **`kazma-gateway`** | [`kazma-gateway/`](kazma-gateway/) | محوّلات WhatsApp وTelegram وDiscord وSlack، وأوامر الشرطة المائلة، والتوجيه أثناء التنفيذ |
| **`kazma-ui`** | [`kazma-ui/`](kazma-ui/) | تطبيق الويب (FastAPI): محادثة متدفقة، ولوحة تحكم، وبيئة تطوير، ووحدة تحكم الذاكرة |
| **`kazma-tui`** | [`kazma-tui/`](kazma-tui/) | الواجهة الطرفية (Textual)، والمحرر، ومدير المستندات |
| **`kazma-skills`** | [`kazma-skills/`](kazma-skills/) | المهارات الأصلية: منصة المستندات، والخزنة، والبحث، والزاحف، وقواعد البيانات وغيرها |
| **`kazma-cli`** | [`kazma-cli/`](kazma-cli/) | أمر `kazma`: `serve` و`ask` و`swarm` و`migrate` و`update` و`docs` وACP |

</div>

---

## التطوير

```bash
python scripts/fast_test.py        # المجموعة الكاملة، على دفعات ومتحمّلة للأعطال (10-20 دقيقة)
pytest tests/test_static_gates.py  # بوابات الفئات وحدها
```

تعمل اختبارات الوحدات والتكامل والأمان والمتصفح (Playwright) في CI مع كل دفع،
ونجاحها تُظهره [شارة CI](https://github.com/KazmaAI/kazma/actions/workflows/ci.yml)
لا رقم مكتوب هنا. كل إصلاح يصل مع اختبار للخطأ، وبوابة لفئة الخطأ كلها، ودليل
على أن البوابة تفشل على الشيفرة القديمة، والقواعد في [`AGENTS.md`](AGENTS.md).
ولا يُسمح لعدد معالجات الاستثناءات العمياء إلا بالنقصان، وتُبقي بوابات ثابتة
الاستدعاءات المعطِّلة بعيدًا عن حلقة الأحداث.

---

## أصل الاسم

أُخذ اسم كاظمه من **كاظمه**، الواحة الساحلية في الكويت: شبكة من آبار المياه
العذبة على طرق التجارة بين الحضارات. وفي عام 633م كانت موقع **معركة ذات
السلاسل**، حين هُزم جيش ربط صفوفه بالسلاسل في جدار واحد جامد أمام مناورة مرنة
لا مركزية. وتستعير كاظمه الصورة: آبار عميقة من الذاكرة، وبوابة واحدة إلى قنوات
كثيرة، وأسراب بدل خطوط معالجة هشّة.

---

## المساهمة والأمان والتواصل

- **المساهمة:** [CONTRIBUTING.md](CONTRIBUTING.md) · [سجل التغييرات](CHANGELOG.md) (بالإنجليزية)
- **بلاغات الأمان:** [SECURITY.ar.md](SECURITY.ar.md)، أو
  [بلاغ خاص](https://github.com/KazmaAI/kazma/security/advisories/new)، أو
  [admin@kazma.ai](mailto:admin@kazma.ai)
- **الموقع:** [kazma.ai](https://kazma.ai/ar/)
- **التجارب والشراكات:** [admin@kazma.ai](mailto:admin@kazma.ai)

## شكر

أشخاص من خارج الفريق حسّنوا كاظمه:

- [Ali Zulfiqar](https://github.com/codewithfourtix): صارت مراجعة نقاط الحفظ في المحرّر تُبقي
  الأسطر التي تبدأ بـ `--` أو `++` حين تقسّم تغييرًا وتستعيد جزءًا منه
  ([#281](https://github.com/KazmaAI/kazma/pull/281)).

## الترخيص

تصدر كاظمه بموجب [رخصة MIT](LICENSE).
