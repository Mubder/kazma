/* Job defaults require an explicit review. No X or model calls in setup. */
'use strict';
const assert = require('node:assert/strict');
global.window = globalThis;
global.t = key => key;
global.showToast = () => {};
global.fetch = () => { throw Error('Unexpected request'); };
global.location = new URL('https://example.invalid/settings?tab=x&setup=job');
global.history = { replaceState(_state, _unused, url) { global.location = url; } };
require('../../kazma-ui/kazma_ui/static/js/settings_integrations.js');
require('../../kazma-ui/kazma_ui/static/js/settings_core.js');
function setup() {
    const page = Object.assign(KazmaSettingsMixins.core(), KazmaSettingsMixins.integrations(), {
        $nextTick() {}, xReplyLoaded: true
    });
    Object.assign(page.xReply, { mode: 'auto', enabled: true, stance_check: false });
    page.xSetupStart('job');
    return page;
}
(async () => {
    const page = setup();
    assert.equal(page.xSetupStep, 'job');
    global.kazmaConfirm = async () => false;
    await page.xSetupUseJob('personal');
    assert.equal(page.xReply.mode, 'auto');
    global.kazmaConfirm = async () => { page.xReply.trigger = 'edited'; return true; };
    await page.xSetupUseJob('personal');
    assert.equal(page.xReply.mode, 'auto');
    assert.equal(page.xReply.trigger, 'edited');
    await page.xSetupUseJob('custom');
    assert.equal(page.xReply.mode, 'auto');
    let calls = 0;
    global.fetch = async () => { ++calls; throw Error('Unexpected request'); };
    await page.saveXReply();
    assert.equal(calls, 0);
    global.kazmaConfirm = async () => true;
    for (const job of ['personal', 'brand', 'support', 'community', 'research', 'official']) {
        const current = setup();
        current.xReply.subjects.push({ id: 'saved', allow_auto: false, libraries: ['saved-library'] });
        await current.xSetupUseJob(job);
        assert.equal(current.xReply.mode, 'draft');
        assert.equal(current.xReply.enabled, false);
        assert.equal(current.xReply.stance_check, true);
        assert.equal(current.xSetupStep, 'connection');
        current.xSetupMove(1);
        assert.equal(current.xSetupStep, 'model');
        current.xReplyAddSubject();
        assert.equal(current.xReply.subjects[1].allow_auto, false);
        assert.equal(current.xReply.subjects[1].side === 'informative', ['research','official','support'].includes(job));
        assert.deepEqual(current.xReplySubjectPayload()[0].libraries, ['saved-library']);
        current.xSetupVisit('invalid');
        assert.equal(current.xSetupStep, 'model');
    }
    assert.equal(calls, 0);
    for (const [english, arabic] of [
        ['Kuwaiti Arabic', 'بالكويتي'], ['Saudi Arabic', 'بالسعودي'], ['Emirati Arabic', 'بالإماراتي'],
        ['Gulf Arabic', 'بالخليجي'], ['Egyptian Arabic', 'بالمصري'], ['formal Arabic', 'بالفصحى'],
        ['Arabic and English', 'بالعربية والإنجليزية'], ['English', 'بالإنجليزية']
    ]) {
        assert.deepEqual(page.xVoiceProposal('', 'Reply in ' + english + ', keep it short'),
            page.xVoiceProposal('', 'رد ' + arabic + '، اختصر'));
        assert.equal(page.xVoiceProposal('', 'رد ' + arabic + '، اختصر').length, 'short');
    }
    for (const [english,arabic,expected] of [
        ['Please reply in Kuwaiti Arabic and keep it short', 'لو سمحت ردّ باللهجة الكويتية واختصر',
            {language:'ar',dialect:'الكويتية',length:'short'}],
        ['Arabic and English, up to two sentences, no slang', 'بالعربية والإنجليزية، بجملتين، بدون عامية',
            {language:'bilingual',dialect:'',length:'standard',slang:'none'}],
        ['English and Arabic and sound natural', 'باللغتين وخله طبيعي',
            {language:'bilingual',dialect:'',slang:'natural'}],
        ['reply in Arabic and English and keep it short', 'رد بالعربي والانجليزي واختصر',
            {language:'bilingual',dialect:'',length:'short'}],
        ['write in English, full length', 'رد بالانجليزي، بالتفصيل', {language:'en',dialect:'',length:'full'}],
        ['رد بالمصري, one sentence', 'egyptian arabic، بجملة واحدة', {language:'ar',dialect:'المصرية',length:'short'}]
    ]) {
        assert.deepEqual(page.xVoiceProposal('', english), expected);
        assert.deepEqual(page.xVoiceProposal('', arabic), expected);
    }
    for (const unsafe of ['do not reply in English', 'لا ترد بالكويتي', 'reply in English, automatically publish',
        'English and do not publish', 'بالكويتي وانشر', 'بجملتين واختصر', 'short and full length',
        'no slang, sound natural', 'English, لا ترد', 'بالكويتي، أكيد يعني!', 'English\u202E',
        'please not in English', 'لا تردّ بالمصري', 'reply in English and enable auto', 'x'.repeat(301),
        'رد بالكويتي، رد بالفصحى', 'رد بالفصحى، انشر', 'reply in English, reply in formal Arabic']) {
        assert.equal(page.xVoiceProposal('', unsafe), null);
    }
    page.xVoiceRequest = 'رد بالكويتي، اختصر';
    global.kazmaConfirm = async () => false;
    await page.xVoiceReview('');
    assert.equal(page.xReply.reply_style.language, 'source');
    global.kazmaConfirm = async () => true;
    await page.xVoiceReview('');
    assert.equal(page.xReply.reply_style.dialect, 'الكويتية');
    assert.equal(page.xReply.reply_style.length, 'short');
    assert.equal(page.xReply.mode, 'auto');
    assert.equal(calls, 0);
    page.xStatus.verified_account_id = '42';
    page.xSetupIdentity('42');
    page.xReplyPreview.text = 'مرحبا';
    global.fetch = async () => ({ ok: true, json: async () => ({ ok: true, draft: 'أهلاً' }) });
    await page.runXReplyPreview();
    assert.ok(Number.isFinite(page.xSetupSeconds));
    page.xSetupIdentity('43');
    assert.equal(page.xSetupSeconds, null);
})().catch(error => { console.error(error); process.exitCode = 1; });
