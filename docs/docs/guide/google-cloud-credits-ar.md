---
id: google-cloud-credits-ar
title: استخدم رصيد Google Cloud (Agent Platform)
sidebar_label: رصيد Google Cloud
description: صِل رصيد Google Cloud الخاص بك بكاظمه بمفتاح Agent Platform، في جلسة واحدة
---

# استخدم رصيد Google Cloud (Agent Platform)

رصيد Google Cloud يدفع ثمن Agent Platform. واجهة Agent Platform API هي الاسم الجديد لدى Google لـ Vertex AI. تصل مفتاحك في الإعدادات. لا يستخدم كاظمه مفتاح AI Studio لهذا.

الخطوات نفسها في نموذج المزوّد (الإعدادات، ثم المزوّدون، ثم إعداد Agent Platform).

## الخطوات

1. افتح console.cloud.google.com واختر المشروع الذي يحمل حساب الفوترة رصيده.

   افتح [console.cloud.google.com](https://console.cloud.google.com/) واستخدم منتقي المشاريع. معرّف المشروع يظهر هناك.

2. افتح واجهات برمجة التطبيقات والخدمات، ثم المكتبة، وفعّل Agent Platform API. هذا هو الاسم الجديد لدى Google لـ Vertex AI.

   [المكتبة](https://console.cloud.google.com/apis/library/aiplatform.googleapis.com)

3. افتح واجهات برمجة التطبيقات والخدمات، ثم بيانات الاعتماد. اختر إنشاء بيانات اعتماد، ثم مفتاح API. في قيود واجهة برمجة التطبيقات اختر Agent Platform API.

   [بيانات الاعتماد](https://console.cloud.google.com/apis/credentials)

4. الصق المفتاح ومعرّف المشروع من منتقي المشاريع والمنطقة. المنطقة الافتراضية هي global.

## ماذا يفعل كاظمه بالمفتاح

يرسل كاظمه المفتاح في ترويسة Google الخاصة به نيابةً عنك. لا تضف الترويسة بنفسك. الترويسة التي يتوقعها Google هي `x-goog-api-key`.

مفتاح AI Studio من aistudio.google.com يُحتسب كرصيد مدفوع مسبقًا. مكانه هو إعداد Google Gemini الآخر.

## بعد الحفظ

يرسل كاظمه رسالة قصيرة واحدة. إذا نجح الفحص قال إن النموذج أجاب. وإذا لم ينجح قال الخطوة التالية: مفتاح جديد، أو تفعيل الواجهة لهذا المشروع، أو المنطقة global، أو مفتاح من Cloud Console بدل مفتاح AI Studio، أو الانتظار بسبب الحصة، أو أن الوصول إلى Google تعذّر. ولا يظهر المفتاح في هذه الجملة.

يمكن لعضو في مساحة أن يحتفظ بمفتاح Agent Platform الخاص به من الإعدادات، ثم حسابي، ثم استخدم مفتاحي. ذلك المفتاح له. ولا يرجع كاظمه إلى بيئة المالك من أجله.
