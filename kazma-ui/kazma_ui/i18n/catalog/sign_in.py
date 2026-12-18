"""Stronger sign-in (Spaces S4-02): a second factor (My account and the
sign-in page), each person's sessions and invitation links (People), and
the invitation page."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # ── The sign-in page's code step ──────────────────────────────────────
    "login.code": {"en": "Code", "ar": "الرمز"},
    "login.name_or_email": {"en": "Name or email", "ar": "الاسم أو البريد الإلكتروني"},
    "login.code_help": {
        "en": "Enter the code from your authenticator app, or one of your recovery codes.",
        "ar": "أدخل الرمز من تطبيق المصادقة، أو أحد رموز الاسترداد.",
    },
    "login.verify": {"en": "Sign in", "ar": "تسجيل الدخول"},
    "login.code_wrong": {"en": "That code is not right.", "ar": "هذا الرمز غير صحيح."},
    "login.code_paused": {
        "en": "Too many wrong codes: codes for this account are not checked for a while. Try again later.",
        "ar": "رموز خاطئة كثيرة: لا تُفحص رموز هذا الحساب لفترة. حاول لاحقًا.",
    },
    "login.secret_in_browser": {
        "en": "The install's secret is a key for programs. In a browser, sign in here with it and your code.",
        "ar": "سرّ التثبيت مفتاح للبرامج. في المتصفح، سجّل الدخول هنا به وبرمزك.",
    },
    "login.everyone_signs_in": {
        "en": "More than one person has an account on this Kazma, so everyone signs in, the owner too, "
              "on this computer as anywhere. The owner signs in with their password or the install's "
              "secret (KAZMA_SECRET in its .env).",
        "ar": "لأكثر من شخص حساب على كاظمه هذه، لذلك يسجّل الجميع الدخول، والمالك أيضًا، على هذا "
              "الحاسوب كما في أي مكان. يسجّل المالك الدخول بكلمة مروره أو بسرّ التثبيت "
              "(KAZMA_SECRET في ملف .env الخاص به).",
    },

    # ── The invitation page ───────────────────────────────────────────────
    "invite.page_title": {"en": "Invitation · Kazma", "ar": "دعوة · كاظمه"},
    "invite.checking": {"en": "Checking the link…", "ar": "جارٍ التحقق من الرابط…"},
    "invite.title": {"en": "You're invited to Kazma", "ar": "أنت مدعو إلى كاظمه"},
    "invite.blurb": {
        "en": "Choose the name you sign in with and a password. Your account gets a space of its own.",
        "ar": "اختر الاسم الذي تسجّل به الدخول وكلمة مرور. يحصل حسابك على مساحة خاصة به.",
    },
    "invite.name": {"en": "Name", "ar": "الاسم"},
    "invite.password": {"en": "Password", "ar": "كلمة المرور"},
    "invite.password_hint": {"en": "At least 8 characters", "ar": "8 أحرف على الأقل"},
    "invite.confirm": {"en": "Password again", "ar": "كلمة المرور مرة أخرى"},
    "invite.create": {"en": "Create my account", "ar": "أنشئ حسابي"},
    "invite.done": {
        "en": "Your account is ready. Sign in with the name and password you chose.",
        "ar": "حسابك جاهز. سجّل الدخول بالاسم وكلمة المرور اللذين اخترتهما.",
    },
    "invite.sign_in": {"en": "Sign in", "ar": "تسجيل الدخول"},
    "invite.closed": {
        "en": "This invitation does not work any more. Ask for a new one.",
        "ar": "هذه الدعوة لم تعد تعمل. اطلب دعوة جديدة.",
    },
    "invite.open_again": {
        "en": "Open the link in your email once more. If you signed in on the way here, that can drop the "
              "invitation from the address the first time.",
        "ar": "افتح الرابط الذي في بريدك مرة أخرى. إن سجّلت الدخول في طريقك إلى هنا، فقد تسقط الدعوة من "
              "العنوان في المرة الأولى.",
    },
    "invite.err_mismatch": {"en": "The passwords are not the same.", "ar": "كلمتا المرور غير متطابقتين."},
    "invite.err_weak_password": {"en": "A password is at least 8 characters.", "ar": "كلمة المرور 8 أحرف على الأقل."},
    "invite.err_bad_name": {"en": "A name is 1 to 64 characters.", "ar": "الاسم من حرف واحد إلى 64 حرفًا."},
    "invite.err_name_taken": {"en": "That name is taken. Choose another.", "ar": "هذا الاسم مستخدم. اختر اسمًا آخر."},
    "invite.err_not_ready": {
        "en": "This Kazma is not ready for a new person yet. Ask whoever invited you.",
        "ar": "كاظمه هذه غير جاهزة لشخص جديد بعد. اسأل من دعاك.",
    },
    "invite.err_failed": {"en": "That did not work. Try again.", "ar": "لم ينجح ذلك. حاول مرة أخرى."},
    "invite.for_email": {"en": "This invitation is for {email}", "ar": "هذه الدعوة موجّهة إلى {email}"},
    "invite.blurb_email": {
        "en": "Choose a name and a password. After that you set up an authenticator app, and your account is "
              "ready. You sign in with your name or this email.",
        "ar": "اختر اسمًا وكلمة مرور، ثم أعدّ تطبيق مصادقة، فيصبح حسابك جاهزًا. "
              "تسجّل الدخول باسمك أو بهذا البريد.",
    },
    "invite.done_email": {
        "en": "Your account is made. Sign in with the name and password you chose to set up your second factor.",
        "ar": "أُنشئ حسابك. سجّل الدخول بالاسم وكلمة المرور اللذين اخترتهما لإعداد عامل التحقق الثاني.",
    },
    "invite.err_email_taken": {
        "en": "This email has an account on this Kazma already. Sign in instead.",
        "ar": "لهذا البريد حساب على كاظمه هذا بالفعل. سجّل الدخول بدلًا من ذلك.",
    },
    "invite.err_name_is_email": {
        "en": "Choose a name, not an email. Other people may see your name.",
        "ar": "اختر اسمًا لا بريدًا إلكترونيًا، فقد يرى الآخرون اسمك.",
    },

    # ── The mail an invitation goes out in (invitation_mail.py) ───────────
    "invite_mail.subject": {"en": "You're invited to Kazma", "ar": "أنت مدعو إلى كاظمه"},
    "invite_mail.intro": {
        "en": "You're invited to join Kazma, a personal AI assistant.",
        "ar": "أنت مدعو إلى الانضمام إلى كاظمه، المساعد الشخصي الذكي.",
    },
    "invite_mail.steps": {
        "en": "Open the link and choose a name and a password. Then set up an authenticator app on your phone. "
              "If you are asked for an email address on the way, use the one this mail came to. If Kazma then "
              "asks for the link, open it from this mail once more.",
        "ar": "افتح الرابط واختر اسمًا وكلمة مرور، ثم أعدّ تطبيق مصادقة على هاتفك. "
              "إن طُلب منك بريد إلكتروني في الطريق، فاستخدم العنوان الذي وصلتك عليه هذه الرسالة. وإن طلب "
              "كاظمه الرابط بعد ذلك، فافتحه من هذه الرسالة مرة أخرى.",
    },
    "invite_mail.join": {"en": "Join Kazma", "ar": "انضم إلى كاظمه"},
    "invite_mail.lasts.one": {"en": "The link works once, for 1 hour.", "ar": "يعمل الرابط مرة واحدة، لمدة ساعة واحدة."},
    "invite_mail.lasts.two": {"en": "The link works once, for {n} hours.", "ar": "يعمل الرابط مرة واحدة، لمدة ساعتين."},
    "invite_mail.lasts.few": {"en": "The link works once, for {n} hours.", "ar": "يعمل الرابط مرة واحدة، لمدة {n} ساعات."},
    "invite_mail.lasts.many": {"en": "The link works once, for {n} hours.", "ar": "يعمل الرابط مرة واحدة، لمدة {n} ساعة."},
    "invite_mail.lasts.other": {"en": "The link works once, for {n} hours.", "ar": "يعمل الرابط مرة واحدة، لمدة {n} ساعة."},
    "invite_mail.copy": {
        "en": "If the button does not open, copy this address into your browser:",
        "ar": "إن لم يُفتح الزر، فانسخ هذا العنوان إلى متصفحك:",
    },
    "invite_mail.ignore": {
        "en": "If you did not expect this, ignore it. Nothing happens unless you open the link and join.",
        "ar": "إن لم تكن تتوقع هذه الرسالة، فتجاهلها. لن يحدث شيء ما لم تفتح الرابط وتنضم.",
    },

    # ── Cloudflare's signed pass (member_gate.py) ─────────────────────────
    "access.refused.title": {"en": "Cloudflare's sign-in is not this account's", "ar": "تسجيل دخول Cloudflare ليس لهذا الحساب"},
    "access.refused.missing": {
        "en": "This request did not come through Cloudflare's sign-in. Open Kazma at its public address.",
        "ar": "لم يمرّ هذا الطلب بتسجيل دخول Cloudflare. افتح كاظمه على عنوانه العام.",
    },
    "access.refused.invalid": {
        "en": "Cloudflare's pass on this request is not valid here. Load the page again; if it goes on, tell the admin.",
        "ar": "تصريح Cloudflare في هذا الطلب غير صالح هنا. أعد تحميل الصفحة، وإن استمر ذلك فأخبر المسؤول.",
    },
    "access.refused.unavailable": {
        "en": "Kazma cannot check Cloudflare's pass right now. Try again in a minute.",
        "ar": "لا تستطيع كاظمه التحقق من تصريح Cloudflare الآن. حاول مرة أخرى بعد دقيقة.",
    },
    "access.refused.no_email": {
        "en": "Your account has no email to check Cloudflare's pass with. Ask the admin to set it on People.",
        "ar": "ليس لحسابك بريد يُقارَن به تصريح Cloudflare. اطلب من المسؤول ضبطه في «الأشخاص».",
    },
    "access.refused.other_person": {
        "en": "You came through Cloudflare with another email than this account's. Sign in to your own account, or "
              "sign out of Cloudflare and come back with the right email.",
        "ar": "دخلت عبر Cloudflare ببريد غير بريد هذا الحساب. سجّل الدخول إلى حسابك أنت، أو سجّل الخروج من "
              "Cloudflare وعُد بالبريد الصحيح.",
    },
    "access.through": {"en": "You came through Cloudflare as {email}.", "ar": "دخلت عبر Cloudflare بصفة {email}."},
    "access.login_through": {
        "en": "You came through Cloudflare as {email}. Sign in to the Kazma account with that email.",
        "ar": "دخلت عبر Cloudflare بصفة {email}. سجّل الدخول إلى حساب كاظمه الذي له هذا البريد.",
    },
    "access.login_owner_only": {
        "en": "There is no valid pass from Cloudflare on this page, so only the owner can sign in here. Everyone "
              "else opens Kazma at its public address.",
        "ar": "لا يوجد تصريح صالح من Cloudflare في هذه الصفحة، لذلك لا يستطيع تسجيل الدخول هنا إلا المالك. "
              "يفتح غيره كاظمه على عنوانها العام.",
    },
    "access.login_unavailable": {
        "en": "Kazma cannot check Cloudflare's pass right now, so only the owner can sign in. Try again in a minute.",
        "ar": "لا تستطيع كاظمه التحقق من تصريح Cloudflare الآن، لذلك لا يستطيع تسجيل الدخول إلا المالك. "
              "حاول مرة أخرى بعد دقيقة.",
    },
    "invite.err_pass_other_person": {
        "en": "This invitation is for another email than the one you gave Cloudflare ({email}). Sign out of "
              "Cloudflare, then open the link again with the email the invitation came to.",
        "ar": "هذه الدعوة لبريد غير الذي أعطيته Cloudflare ({email}). سجّل الخروج من Cloudflare، ثم افتح الرابط "
              "مرة أخرى بالبريد الذي وصلت إليه الدعوة.",
    },
    "invite.err_pass_missing": {
        "en": "Open the link at Kazma's public address: this page did not come through Cloudflare's sign-in.",
        "ar": "افتح الرابط على عنوان كاظمه العام: لم تمرّ هذه الصفحة بتسجيل دخول Cloudflare.",
    },
    "invite.err_pass_unavailable": {
        "en": "Kazma cannot check Cloudflare's pass right now. Open the link again in a minute.",
        "ar": "لا تستطيع كاظمه التحقق من تصريح Cloudflare الآن. افتح الرابط مرة أخرى بعد دقيقة.",
    },
    "invite.cloudflare_sign_out": {"en": "Sign out of Cloudflare", "ar": "تسجيل الخروج من Cloudflare"},

    # ── People: the check of Cloudflare's pass ───────────────────────────
    "access.title": {"en": "Cloudflare's signed pass", "ar": "تصريح Cloudflare الموقّع"},
    "access.help": {
        "en": "For a Kazma behind Cloudflare Access. Kazma checks the signed pass Cloudflare sends with each request "
              "and answers a member only when it names their own email. It signs nobody in. Your own sign-in never "
              "depends on it.",
        "ar": "لكاظمه خلف Cloudflare Access. تتحقق كاظمه من التصريح الموقّع الذي ترسله Cloudflare مع كل طلب، ولا "
              "تجيب العضو إلا إذا حمل التصريح بريده هو. لا يسجّل دخول أحد، ولا يعتمد عليه تسجيل دخولك أنت.",
    },
    "access.team": {"en": "Team address", "ar": "عنوان الفريق"},
    "access.audience": {"en": "Application Audience (AUD) tag", "ar": "وسم جمهور التطبيق (AUD)"},
    "access.turn_on": {"en": "Check the pass", "ar": "تحقّق من التصريح"},
    "access.turn_off": {"en": "Stop checking", "ar": "أوقف التحقق"},
    "access.is_on": {"en": "Checked on every member's request", "ar": "يُتحقَّق منه في كل طلب من عضو"},
    "access.is_off": {"en": "Not checked", "ar": "لا يُتحقَّق منه"},
    "access.keys_read": {"en": "Cloudflare's keys were read {when}.", "ar": "قُرئت مفاتيح Cloudflare في {when}."},
    "access.keys_not_yet": {
        "en": "Cloudflare's keys are read at the next member's request.",
        "ar": "تُقرأ مفاتيح Cloudflare عند طلب العضو التالي.",
    },
    "access.keys_unreadable": {
        "en": "Cloudflare's keys cannot be read right now.", "ar": "لا يمكن قراءة مفاتيح Cloudflare الآن."},
    "access.without_email.zero": {"en": "Every member has an email.", "ar": "لكل عضو بريد."},
    "access.without_email.one": {
        "en": "1 person has no email and is refused while this is on. Set it above.",
        "ar": "شخص واحد ليس له بريد ويُرفض ما دام هذا مفعّلًا. اضبطه أعلاه."},
    "access.without_email.two": {
        "en": "{n} people have no email and are refused while this is on. Set it above.",
        "ar": "شخصان ليس لهما بريد ويُرفضان ما دام هذا مفعّلًا. اضبطه أعلاه."},
    "access.without_email.few": {
        "en": "{n} people have no email and are refused while this is on. Set it above.",
        "ar": "{n} أشخاص ليس لهم بريد ويُرفضون ما دام هذا مفعّلًا. اضبطه أعلاه."},
    "access.without_email.many": {
        "en": "{n} people have no email and are refused while this is on. Set it above.",
        "ar": "{n} شخصًا ليس لهم بريد ويُرفضون ما دام هذا مفعّلًا. اضبطه أعلاه."},
    "access.without_email.other": {
        "en": "{n} people have no email and are refused while this is on. Set it above.",
        "ar": "{n} شخص ليس لهم بريد ويُرفضون ما دام هذا مفعّلًا. اضبطه أعلاه."},
    "access.err_bad_team": {
        "en": "A team address looks like name.cloudflareaccess.com.",
        "ar": "يبدو عنوان الفريق هكذا: name.cloudflareaccess.com.",
    },
    "access.err_bad_audience": {
        "en": "The AUD tag is 64 letters and digits, on the application's overview at Cloudflare.",
        "ar": "وسم AUD من 64 حرفًا ورقمًا، ويظهر في صفحة التطبيق لدى Cloudflare.",
    },
    "access.err_keys_unreadable": {
        "en": "Cloudflare's keys could not be read at that address, so nothing was changed. Check the team address.",
        "ar": "تعذّرت قراءة مفاتيح Cloudflare على ذلك العنوان، فلم يتغيّر شيء. تحقّق من عنوان الفريق.",
    },
    "access.err_session_only": {
        "en": "This is changed from your own sign-in, never with the install's secret or a token.",
        "ar": "يُغيَّر هذا من تسجيل دخولك أنت، لا بسرّ التثبيت ولا برمز.",
    },
    "access.off_title": {"en": "Stop checking Cloudflare's pass?", "ar": "إيقاف التحقق من تصريح Cloudflare؟"},
    "access.off_confirm": {
        "en": "Anyone who comes through Cloudflare and knows a member's password and code could use that account.",
        "ar": "سيستطيع كل من يمر عبر Cloudflare ويعرف كلمة مرور عضو ورمزه استخدام ذلك الحساب.",
    },
    "access.people_through": {"en": "Came through Cloudflare as {email}, {when}", "ar": "دخل عبر Cloudflare بصفة {email}، {when}"},

    # ── Setting up the second factor at the join (second_factor.html) ─────
    "second_factor.page_title": {"en": "Second factor · Kazma", "ar": "عامل التحقق الثاني · كاظمه"},
    "second_factor.title": {"en": "Set up your second factor", "ar": "أعدّ عامل التحقق الثاني"},
    "second_factor.intro": {
        "en": "Your account needs one before you can use Kazma: a code from an authenticator app on your phone "
              "(Google Authenticator, Microsoft Authenticator, 1Password or any other).",
        "ar": "يحتاج حسابك إليه قبل أن تستخدم كاظمه: رمز من تطبيق مصادقة على هاتفك "
              "(Google Authenticator أو Microsoft Authenticator أو 1Password أو غيرها).",
    },
    "second_factor.start": {"en": "Show my key", "ar": "أظهر مفتاحي"},
    "second_factor.finish": {"en": "Turn on and continue", "ar": "فعّل وتابع"},
    "second_factor.continue": {"en": "I kept them, open Kazma", "ar": "حفظتها، افتح كاظمه"},
    "second_factor.sign_out": {"en": "Sign out", "ar": "تسجيل الخروج"},

    # ── My account: the second factor ────────────────────────────────────
    "sign_in.title": {"en": "Second factor", "ar": "عامل التحقق الثاني"},
    "sign_in.intro": {
        "en": "After your password, Kazma asks for a code from an authenticator app on your phone. "
              "Someone who learns your password still cannot sign in.",
        "ar": "بعد كلمة المرور، تطلب كاظمه رمزًا من تطبيق مصادقة على هاتفك. "
              "من يعرف كلمة مرورك لا يستطيع تسجيل الدخول مع ذلك.",
    },
    "sign_in.load_failed": {"en": "Your second factor cannot be read right now.", "ar": "لا يمكن قراءة عامل التحقق الثاني الآن."},
    "sign_in.on": {"en": "On", "ar": "مفعّل"},
    "sign_in.off": {"en": "Off", "ar": "غير مفعّل"},
    "sign_in.turn_on": {"en": "Turn on", "ar": "تفعيل"},
    "sign_in.scan_or_type": {
        "en": "Add this key to your authenticator app (open the link on your phone, or type the key), "
              "then enter the code it shows. The key is shown once.",
        "ar": "أضف هذا المفتاح إلى تطبيق المصادقة (افتح الرابط على هاتفك، أو اكتب المفتاح)، "
              "ثم أدخل الرمز الذي يظهره. يظهر المفتاح مرة واحدة.",
    },
    "sign_in.open_in_app": {"en": "Open in the app", "ar": "افتح في التطبيق"},
    "sign_in.first_code": {"en": "Code from the app", "ar": "الرمز من التطبيق"},
    "sign_in.confirm": {"en": "Turn on", "ar": "تفعيل"},
    "sign_in.recovery_once": {
        "en": "Your recovery codes, shown once. Keep them somewhere safe: each signs in once if you lose your phone.",
        "ar": "رموز الاسترداد، تظهر مرة واحدة. احفظها في مكان آمن: كل رمز يسجّل الدخول مرة واحدة إن فقدت هاتفك.",
    },
    "sign_in.copy_codes": {"en": "Copy the codes", "ar": "انسخ الرموز"},
    "sign_in.codes_kept": {"en": "I kept them", "ar": "حفظتها"},
    "sign_in.off_code": {"en": "A code to turn it off", "ar": "رمز لإيقافه"},
    "sign_in.turn_off": {"en": "Turn off", "ar": "إيقاف"},
    "sign_in.on_since": {"en": "On since {when}.", "ar": "مفعّل منذ {when}."},
    "sign_in.recovery_left.zero": {"en": "No recovery codes left.", "ar": "لم يتبقَّ أي رمز استرداد."},
    "sign_in.recovery_left.one": {"en": "1 recovery code left.", "ar": "تبقّى رمز استرداد واحد."},
    "sign_in.recovery_left.two": {"en": "{n} recovery codes left.", "ar": "تبقّى رمزا استرداد."},
    "sign_in.recovery_left.few": {"en": "{n} recovery codes left.", "ar": "تبقّت {n} رموز استرداد."},
    "sign_in.recovery_left.many": {"en": "{n} recovery codes left.", "ar": "تبقّى {n} رمز استرداد."},
    "sign_in.recovery_left.other": {"en": "{n} recovery codes left.", "ar": "تبقّى {n} رمز استرداد."},
    "sign_in.turned_on": {"en": "Your second factor is on.", "ar": "تم تفعيل عامل التحقق الثاني."},
    "sign_in.turned_off": {"en": "Your second factor is off.", "ar": "تم إيقاف عامل التحقق الثاني."},
    "sign_in.copied": {"en": "Copied", "ar": "تم النسخ"},
    "sign_in.err_wrong_code": {"en": "That code is not right.", "ar": "هذا الرمز غير صحيح."},
    "sign_in.err_already_on": {"en": "A second factor is on already.", "ar": "عامل التحقق الثاني مفعّل بالفعل."},
    "sign_in.err_not_on": {"en": "No second factor is on.", "ar": "لا يوجد عامل تحقق ثانٍ مفعّل."},
    "sign_in.err_nothing_begun": {"en": "Start again: no second factor is waiting.", "ar": "ابدأ من جديد: لا يوجد عامل تحقق ثانٍ بالانتظار."},
    "sign_in.err_too_long_ago": {"en": "That was too long ago. Start again.", "ar": "مرّ وقت طويل. ابدأ من جديد."},
    "sign_in.err_no_vault": {
        "en": "A second factor is kept in the vault, and this install has none.",
        "ar": "يُحفظ عامل التحقق الثاني في الخزنة، وهذا التثبيت ليس فيه خزنة.",
    },
    "sign_in.err_own_sign_in": {"en": "Set this from your own sign-in.", "ar": "اضبط هذا من تسجيل دخولك أنت."},
    "sign_in.err_unavailable": {"en": "This cannot be read right now. Try again.", "ar": "لا يمكن قراءة هذا الآن. حاول مرة أخرى."},
    "sign_in.err_no_session": {"en": "That session has ended already.", "ar": "انتهت تلك الجلسة بالفعل."},
    "sign_in.err_bad_hours": {"en": "An invitation lasts 1 to 72 hours.", "ar": "تدوم الدعوة من ساعة إلى 72 ساعة."},
    "sign_in.err_spaces_off": {"en": "Invitations work once Spaces is on.", "ar": "تعمل الدعوات بعد تفعيل المساحات."},
    "sign_in.err_not_ready": {
        "en": "This install is not ready for a second person yet.",
        "ar": "هذا التثبيت غير جاهز لشخص ثانٍ بعد.",
    },
    "sign_in.err_failed": {"en": "That did not work. Try again.", "ar": "لم ينجح ذلك. حاول مرة أخرى."},
    "sign_in.err_paused": {
        "en": "Too many wrong codes: codes are not checked for a while. Try again later.",
        "ar": "رموز خاطئة كثيرة: لا تُفحص الرموز لفترة. حاول لاحقًا.",
    },
    "sign_in.err_session_only": {
        "en": "This is done from a signed-in admin's session, never with the install's secret or a token.",
        "ar": "يُنفَّذ هذا من جلسة مسؤول مسجّل الدخول، لا بسرّ التثبيت ولا برمز.",
    },
    "sign_in.password_again": {"en": "Your password, to turn it on", "ar": "كلمة مرورك، للتفعيل"},
    "sign_in.password_secret": {
        "en": "The install's secret (KAZMA_SECRET), to turn it on",
        "ar": "سرّ التثبيت (KAZMA_SECRET)، للتفعيل",
    },
    "sign_in.err_wrong_password": {"en": "That password is not right.", "ar": "كلمة المرور هذه غير صحيحة."},
    "sign_in.err_no_password": {
        "en": "Your account has no password of its own, so Kazma cannot ask for it. Ask the admin to set one "
              "(People, Reset password).",
        "ar": "ليس لحسابك كلمة مرور خاصة به، فلا تستطيع كاظمه طلبها. اطلب من المسؤول تعيين واحدة "
              "(الأشخاص، إعادة تعيين كلمة المرور).",
    },
    "sign_in.reset_chat_apps": {
        "en": "Also switch off their chat apps until they sign in again",
        "ar": "أوقف تطبيقات المحادثة لديه أيضًا حتى يسجّل الدخول من جديد",
    },
    "sign_in.reset_chat_apps_why": {
        "en": "A lost phone may still have them, and they answer with no password or code.",
        "ar": "قد تبقى على الهاتف المفقود، وهي تجيب دون كلمة مرور أو رمز.",
    },
    "sign_in.notice_chat_apps_title": {"en": "Your chat apps were switched off", "ar": "أُوقفت تطبيقات المحادثة لديك"},
    "sign_in.notice_chat_apps_body": {
        "en": "On {when}, when your second factor was reset, your chat apps were switched off too, in case a lost "
              "phone still had them. Ask the admin to switch them on again.",
        "ar": "في {when}، عند إعادة ضبط عامل التحقق الثاني لديك، أُوقفت تطبيقات المحادثة أيضًا، تحسّبًا لبقائها على "
              "هاتف مفقود. اطلب من المسؤول إعادة تشغيلها.",
    },
    "sign_in.err_code_session_only": {
        "en": "Sign out, then sign in with your password and your code: this needs both.",
        "ar": "سجّل الخروج، ثم سجّل الدخول بكلمة مرورك ورمزك: يحتاج هذا إلى كليهما.",
    },
    "sign_in.err_fresh_sign_in": {
        "en": "Your second factor was taken off since you signed in here. Sign out, sign in with your password, "
              "then turn a new one on.",
        "ar": "أُزيل عامل التحقق الثاني لديك منذ سجّلت الدخول هنا. سجّل الخروج، ثم سجّل الدخول بكلمة مرورك، ثم فعّل "
              "عاملًا جديدًا.",
    },
    "sign_in.owner_no_factor": {
        "en": "You have no second factor yet. Until you turn one on in My account, a program that holds the "
              "install's secret could also invite by email in your name, set a person's email or reset their "
              "second factor.",
        "ar": "ليس لديك عامل تحقق ثانٍ بعد. وحتى تفعّله في «حسابي»، يستطيع أي برنامج يحمل سرّ التثبيت أن يدعو "
              "بالبريد باسمك، أو يضبط بريد شخص، أو يعيد ضبط عامل التحقق الثاني لديه.",
    },
    "sign_in.err_own_in_my_account": {
        "en": "Your own second factor is turned off in My account, with a code.",
        "ar": "يُوقَف عامل التحقق الثاني الخاص بك من «حسابي»، برمز.",
    },
    "sign_in.paused_note": {
        "en": "Wrong codes paused the checks of your codes at {when}. If that was not you, change your password.",
        "ar": "أوقفت رموز خاطئة فحص رموزك في {when}. إن لم تكن أنت، غيّر كلمة مرورك.",
    },
    "sign_in.auto_login_note": {
        "en": "On this computer Kazma doesn't ask for the code: it signs you in by itself here "
              "(the auto-login). Elsewhere it asks, on your local network too.",
        "ar": "على هذا الحاسوب لا تطلب كاظمه الرمز: تسجّل دخولك بنفسها هنا (الدخول التلقائي). "
              "في أي مكان آخر تطلبه، وعلى شبكتك المحلية أيضًا.",
    },
    "sign_in.install_secret_note": {
        "en": "The install's secret (KAZMA_SECRET, in the install's .env) is a full key for programs: "
              "the second factor does not cover it. Keep it as you keep a password, and never put it "
              "in a browser.",
        "ar": "سرّ التثبيت (KAZMA_SECRET، في ملف .env الخاص بالتثبيت) مفتاح كامل للبرامج: لا يشمله "
              "عامل التحقق الثاني. احفظه كما تحفظ كلمة مرور، ولا تضعه في متصفح أبدًا.",
    },
    "sign_in.via_this_computer": {"en": "This computer (auto-login)", "ar": "هذا الحاسوب (دخول تلقائي)"},
    "sign_in.via_local_network": {"en": "The local network (auto-login)", "ar": "الشبكة المحلية (دخول تلقائي)"},
    "sign_in.via_secret_header": {"en": "A browser with the install's secret", "ar": "متصفح بسرّ التثبيت"},
    "sign_in.via_auto": {"en": "Auto-login", "ar": "دخول تلقائي"},
    "sign_in.via_signed_in": {"en": "Signed in", "ar": "تسجيل دخول"},

    # ── My account and People: sessions ─────────────────────────────────
    "sign_in.end": {"en": "End", "ar": "إنهاء"},
    "sign_in.end_mine_title": {"en": "End this session?", "ar": "إنهاء هذه الجلسة؟"},
    "sign_in.end_mine_confirm": {"en": "That device signs in again.", "ar": "يسجّل ذلك الجهاز الدخول من جديد."},
    "sign_in.session_ended": {"en": "That session has ended.", "ar": "انتهت تلك الجلسة."},
    "sign_in.end_one_title": {"en": "End this session of {name}?", "ar": "إنهاء هذه الجلسة لـ {name}؟"},
    "sign_in.end_one_confirm": {
        "en": "They sign in again on that device. They are told the next time they sign in.",
        "ar": "يسجّل الدخول من جديد على ذلك الجهاز، ويُبلَّغ بذلك عند تسجيل دخوله القادم.",
    },
    "sign_in.people_second_factor": {"en": "Second factor:", "ar": "عامل التحقق الثاني:"},
    "sign_in.people_sessions": {"en": "Sessions", "ar": "الجلسات"},
    "sign_in.people_sessions_of": {"en": "The sessions of {name}", "ar": "جلسات {name}"},
    "sign_in.sessions_failed": {"en": "Their sessions cannot be read right now.", "ar": "لا يمكن قراءة جلساته الآن."},
    "sign_in.reset": {"en": "Reset second factor", "ar": "إعادة ضبط عامل التحقق الثاني"},
    "sign_in.reset_of": {"en": "Reset the second factor of {name}", "ar": "إعادة ضبط عامل التحقق الثاني لـ {name}"},
    "sign_in.reset_title": {"en": "Reset {name}'s second factor?", "ar": "إعادة ضبط عامل التحقق الثاني لـ {name}؟"},
    "sign_in.reset_confirm": {
        "en": "They are signed out everywhere and sign in with their password alone until they turn a new one on. "
              "They are told the next time they sign in.",
        "ar": "يُسجَّل خروجه من كل مكان، ثم يسجّل الدخول بكلمة المرور وحدها حتى يفعّل عاملًا جديدًا، ويُبلَّغ بذلك عند "
              "تسجيل دخوله القادم.",
    },
    "sign_in.reset_confirm_required": {
        "en": "They are signed out everywhere. Their password then opens one page only, where they set up a new one. "
              "They are told the next time they sign in.",
        "ar": "يُسجَّل خروجه من كل مكان، ثم تفتح كلمة مروره صفحة واحدة فقط يُعدّ فيها عاملًا جديدًا، ويُبلَّغ بذلك عند "
              "تسجيل دخوله القادم.",
    },
    "sign_in.reset_done": {"en": "Their second factor is off.", "ar": "تم إيقاف عامل التحقق الثاني لديه."},

    # ── People: invitations ──────────────────────────────────────────────
    "sign_in.invitations_title": {"en": "Invitations", "ar": "الدعوات"},
    "sign_in.invitations_help": {
        "en": "A link that makes one account, then stops working. It runs out after the hours you choose (72 at most). "
              "With an email, Kazma sends it from your connected mail account, and they must set up a second factor "
              "to join. Without one, send the link yourself; it is shown once.",
        "ar": "رابط يُنشئ حسابًا واحدًا ثم يتوقف عن العمل، وينتهي بعد عدد الساعات الذي تختاره (72 كحد أقصى). "
              "مع بريد إلكتروني، ترسله كاظمه من حساب بريدك المتصل، ويلزم المدعوَّ إعداد عامل تحقق ثانٍ للانضمام. "
              "ومن دونه، أرسل الرابط بنفسك؛ يظهر مرة واحدة.",
    },
    "sign_in.invite_email": {"en": "Their email (optional)", "ar": "بريده الإلكتروني (اختياري)"},
    "sign_in.invite_language": {"en": "The email's language", "ar": "لغة الرسالة"},
    "sign_in.invite_send": {"en": "Invite by email", "ar": "ادعُ بالبريد"},
    "sign_in.resend": {"en": "Send again", "ar": "أعد الإرسال"},
    "sign_in.resend_to": {"en": "Send the invitation for {email} again", "ar": "إعادة إرسال الدعوة الموجّهة إلى {email}"},
    "sign_in.resend_title": {"en": "Send this invitation again?", "ar": "إعادة إرسال هذه الدعوة؟"},
    "sign_in.resend_confirm": {
        "en": "Kazma emails a new link to {email}. The links sent before stop working.",
        "ar": "ترسل كاظمه رابطًا جديدًا إلى {email}، وتتوقف الروابط السابقة عن العمل.",
    },
    "sign_in.revoke_of": {"en": "Revoke the invitation for {who}", "ar": "إلغاء الدعوة الموجّهة إلى {who}"},
    "sign_in.mail_sent_now": {"en": "The invitation was sent to {email}.", "ar": "أُرسلت الدعوة إلى {email}."},
    "sign_in.mail_not_sent_now": {
        "en": "The invitation was made, but its email was not sent. {why} Copy the link below and send it yourself.",
        "ar": "أُنشئت الدعوة، لكن رسالتها لم تُرسل. {why} انسخ الرابط أدناه وأرسله بنفسك.",
    },
    "sign_in.mail_unknown_now": {
        "en": "The invitation was made, but the mail server did not say whether its email went. It may have arrived: "
              "ask them before you send it again.",
        "ar": "أُنشئت الدعوة، لكن خادم البريد لم يؤكد إرسال رسالتها. ربما وصلت: اسأل المدعوَّ قبل أن تعيد إرسالها.",
    },
    "sign_in.mail_sent": {"en": "Email sent", "ar": "أُرسلت الرسالة"},
    "sign_in.mail_sending": {"en": "Sending the email", "ar": "جارٍ إرسال الرسالة"},
    "sign_in.mail_not_sent": {"en": "Email not sent", "ar": "لم تُرسل الرسالة"},
    "sign_in.mail_unknown": {"en": "The email may not have arrived", "ar": "ربما لم تصل الرسالة"},
    "sign_in.mail_why_no_public_address": {
        "en": "Kazma does not know its public address: set KAZMA_PUBLIC_URL to the https address people open.",
        "ar": "لا تعرف كاظمه عنوانها العام: اضبط KAZMA_PUBLIC_URL على عنوان https الذي يفتحه الناس.",
    },
    "sign_in.mail_why_not_connected": {
        "en": "No mail account is connected (Settings, Email).",
        "ar": "لا يوجد حساب بريد متصل (الإعدادات، البريد الإلكتروني).",
    },
    "sign_in.mail_why_sign_in_lost": {
        "en": "Your mail account needs to be connected again (Settings, Email).",
        "ar": "يحتاج حساب بريدك إلى إعادة الاتصال (الإعدادات، البريد الإلكتروني).",
    },
    "sign_in.mail_why_refused": {"en": "The mail server refused it.", "ar": "رفضه خادم البريد."},
    "sign_in.mail_why_no_connection": {
        "en": "The mail server could not be reached.", "ar": "تعذّر الوصول إلى خادم البريد."},
    "sign_in.mail_why_no_backend": {
        "en": "This install has no mail part.", "ar": "لا يتضمن هذا التثبيت جزء البريد."},
    "sign_in.err_bad_email": {"en": "That is not an email address.", "ar": "هذا ليس عنوان بريد إلكتروني."},
    "sign_in.err_email_taken": {
        "en": "Someone on this Kazma has that email already.",
        "ar": "لشخص على كاظمه هذا ذلك البريد بالفعل.",
    },
    "sign_in.err_already_invited": {
        "en": "An open invitation is for that email already. Send that one again, or revoke it.",
        "ar": "توجد دعوة مفتوحة لذلك البريد بالفعل. أعد إرسالها أو ألغها.",
    },
    "sign_in.err_mail_in_progress": {"en": "Its email is being sent now.", "ar": "يجري إرسال رسالتها الآن."},
    "sign_in.err_invite_session_only": {
        "en": "Kazma sends mail for you only from your own sign-in, never with the install's secret or a token.",
        "ar": "لا ترسل كاظمه بريدًا عنك إلا من تسجيل دخولك أنت، لا بسرّ التثبيت ولا برمز.",
    },
    "sign_in.people_email": {"en": "Email:", "ar": "البريد الإلكتروني:"},
    "sign_in.people_no_email": {"en": "None", "ar": "لا يوجد"},
    "sign_in.people_email_proved": {"en": "Proved {when}", "ar": "أُثبت في {when}"},
    "sign_in.people_email_unproved": {"en": "Not proved", "ar": "غير مثبت"},
    "sign_in.people_set_email": {"en": "Set email", "ar": "ضبط البريد"},
    "sign_in.people_set_email_of": {"en": "Set the email of {name}", "ar": "ضبط بريد {name}"},
    "sign_in.people_set_email_title": {"en": "The email of {name}", "ar": "بريد {name}"},
    "sign_in.people_set_email_help": {
        "en": "They can sign in with it as well as with their name. Leave it empty to take it away. They are told.",
        "ar": "يستطيع تسجيل الدخول به كما باسمه. اتركه فارغًا لإزالته. ويُبلَّغ بذلك.",
    },
    "sign_in.people_email_set": {"en": "Their email was set.", "ar": "ضُبط بريده."},
    "sign_in.my_email": {"en": "Your email: {email}. You can sign in with it.", "ar": "بريدك: {email}. يمكنك تسجيل الدخول به."},
    "sign_in.ask_body": {
        "en": "Your account has no second factor: a password alone opens it. Add one in My account. It takes a "
              "minute.",
        "ar": "ليس لحسابك عامل تحقق ثانٍ: كلمة المرور وحدها تفتحه. أضف واحدًا في «حسابي»، ولا يستغرق ذلك سوى دقيقة.",
    },
    "sign_in.notice_email_title": {"en": "Your email was changed", "ar": "تغيّر بريدك"},
    "sign_in.notice_email_body": {
        "en": "On {when}, the admin set or took away the email you can sign in with. If you did not expect this, "
              "tell them.",
        "ar": "في {when}، ضبط المسؤول البريد الذي يمكنك تسجيل الدخول به أو أزاله. إن لم تتوقع ذلك، أخبره.",
    },
    "sign_in.invite_name": {"en": "Their name (they can change it)", "ar": "اسمه (يستطيع تغييره)"},
    "sign_in.invite_hours": {"en": "Works for (hours)", "ar": "يعمل لمدة (ساعات)"},
    "sign_in.invite_make": {"en": "Make an invitation link", "ar": "أنشئ رابط دعوة"},
    "sign_in.invite_link_once": {"en": "The link, shown once:", "ar": "الرابط، يظهر مرة واحدة:"},
    "sign_in.copy_link": {"en": "Copy the link", "ar": "انسخ الرابط"},
    "sign_in.invitations_failed": {"en": "The invitations cannot be read right now.", "ar": "لا يمكن قراءة الدعوات الآن."},
    "sign_in.invitations_none": {"en": "No invitations yet.", "ar": "لا توجد دعوات بعد."},
    "sign_in.invite_open": {"en": "Open", "ar": "مفتوحة"},
    "sign_in.invite_used": {"en": "Used", "ar": "مستخدمة"},
    "sign_in.invite_revoked": {"en": "Revoked", "ar": "ملغاة"},
    "sign_in.invite_expired": {"en": "Ran out", "ar": "منتهية"},
    "sign_in.invite_until": {"en": "Until {when}", "ar": "حتى {when}"},
    "sign_in.revoke": {"en": "Revoke", "ar": "إلغاء"},
    "sign_in.revoke_title": {"en": "Revoke this invitation?", "ar": "إلغاء هذه الدعوة؟"},
    "sign_in.revoke_confirm": {"en": "The link stops working now.", "ar": "يتوقف الرابط عن العمل الآن."},

    # ── Notices told to the person ───────────────────────────────────────
    "sign_in.notice_reset_title": {"en": "Your second factor was reset", "ar": "تمت إعادة ضبط عامل التحقق الثاني لديك"},
    "sign_in.notice_reset_body": {
        "en": "The admin turned your second factor off on {when}: you sign in with your password alone until you "
              "turn a new one on in My account. If you did not ask for this, tell them.",
        "ar": "أوقف المسؤول عامل التحقق الثاني لديك في {when}: تسجّل الدخول بكلمة المرور وحدها حتى تفعّل عاملًا "
              "جديدًا في حسابي. إن لم تطلب ذلك، أخبره.",
    },
    "sign_in.notice_session_title": {"en": "One of your sessions was ended", "ar": "أُنهيت إحدى جلساتك"},
    "sign_in.notice_session_body": {
        "en": "The admin ended one of your sessions on {when}: you sign in again on that device. "
              "If you did not expect this, tell them.",
        "ar": "أنهى المسؤول إحدى جلساتك في {when}: تسجّل الدخول من جديد على ذلك الجهاز. إن لم تتوقع ذلك، أخبره.",
    },
    "sign_in.notice_paused_title": {"en": "Sign-ins to your account were paused", "ar": "أُوقفت محاولات الدخول إلى حسابك مؤقتًا"},
    "sign_in.notice_paused_body": {
        "en": "On {when}, so many wrong passwords were tried for your account that sign-ins to it were paused for a "
              "while, except from places you signed in from before. If that was not you, change your password and "
              "turn on a second factor.",
        "ar": "في {when}، جُرّبت كلمات مرور خاطئة كثيرة لحسابك، فأُوقفت محاولات الدخول إليه لفترة، إلا من الأماكن التي "
              "سجّلت الدخول منها من قبل. إن لم يكن ذلك أنت، غيّر كلمة المرور وفعّل عامل تحقق ثانيًا.",
    },
    "sign_in.notice_codes_paused_title": {
        "en": "Wrong codes paused your second factor",
        "ar": "أوقفت رموز خاطئة عامل التحقق الثاني لديك",
    },
    "sign_in.notice_codes_paused_body": {
        "en": "On {when}, five wrong codes were tried for your account, so its codes were not checked for a while, "
              "from every place. Someone who tries codes has your password: if that was not you, change it now.",
        "ar": "في {when}، جُرّبت خمسة رموز خاطئة لحسابك، فلم تُفحص رموزه لفترة، من كل مكان. من يجرّب الرموز يعرف "
              "كلمة مرورك: إن لم يكن ذلك أنت، غيّرها الآن.",
    },
}
