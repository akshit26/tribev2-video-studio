"""Quick intake, automatic viral research, concept selection and locked-hook edits.

Generation and research are mocked; the actual app HTML, JS and CSS are served.
"""
import copy
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get('WRITER_TEST_BASE_URL', 'http://127.0.0.1:8765')


def main():
    requests, events, errors, jobs, research_jobs, drafts = [], [], [], {}, {}, {}
    fail_research = False
    hooks = [dict(angle=label, spoken=line, concept='A creator shows '+concept,
                  payoff='The notebook catches the idea.', why_stop='A recognizable moment.', creative_route=kind)
             for label, line, concept, kind in [
                 ('Forgotten thought', 'My ideas disappear between breakfast and the door.', 'a forgotten shopping list.', 'relatable'),
                 ('Small discovery', 'This blank page remembers more than my phone.', 'a distraction-free place for notes.', 'curiosity'),
                 ('Everyday rant', 'My shopping list has escaped again.', 'the moment a shopping list goes missing.', 'rant'),
                 ('Quick routine', 'My notebook has one very specific job.', 'a practical note-taking habit.', 'routine')]]

    def handler(route):
        nonlocal fail_research
        req = route.request
        path = urlsplit(req.url).path
        if path == '/api/scripts/engines':
            return route.fulfill(json=dict(default_backend='team',team_configured=True,
                groq_configured=True,mistral_configured=True,nvidia_token_configured=True,
                token_configured=False,local_models=[],models=[]))
        if path == '/api/scripts/research/config':
            return route.fulfill(json=dict(configured=True,muse_configured=True,
                groq_configured=True,mistral_configured=True,active_id=None,min_views=100000))
        if path == '/api/scripts/research':
            if req.method == 'GET':
                return route.fulfill(json=[])
            body = req.post_data_json
            rid = format(len(research_jobs)+1, '032x')
            events.append('research')
            state = dict(id=rid, brief=dict(body, niche='fmcg'), status='completed', stage='Muse research ready',
                         result=dict(kind='video_patterns', summary='Verified public video patterns.', rules=[],
                                     sources=[dict(id='V1', title='Real public reference', url='https://www.youtube.com/watch?v=abcdefghijk',
                                                   views=150000, excerpt='Original video evidence.', evidence='150,000 observed public views.')]))
            if fail_research:
                state.update(status='failed', stage='No qualified references', error='No videos with verified 100,000+ views were found.')
            research_jobs[rid] = state
            return route.fulfill(status=202, json=dict(state, status='queued', stage='Searching public videos'))
        if path.startswith('/api/scripts/research/'):
            return route.fulfill(json=research_jobs[path.rsplit('/', 1)[1]])
        if path == '/api/scripts':
            if req.method == 'GET':
                return route.fulfill(json=[])
            body = req.post_data_json
            requests.append(body)
            events.append(body['mode'])
            sid = format(len(jobs)+100, '032x')
            state = dict(id=sid, brief=body['brief'], status='completed', stage='Four concepts ready')
            if body['mode'] == 'hooks':
                state['hook_options'] = dict(hooks=copy.deepcopy(hooks), review_status='approved',
                    format_recommendations=[dict(id='rant', label='Relatable mini-rant', reason='A quick familiar payoff.', recommended=True)])
            else:
                hook = body['selected_hook']
                text = (hook['spoken']+'\n[B-ROLL: Hold notebook] A blank page catches the thought before it disappears. '
                        '[B-ROLL: Write a list] Put the list beside the idea. [B-ROLL: Close notebook] Take it along for the day.')
                if body.get('revision_notes'):
                    text += ' The ending is now funnier.'
                state.update(stage='Script ready', parent_script_id=body.get('parent_script_id'),
                    result=dict(pipeline_version='actor-critic-v1', approved=True, selected_hook=hook,
                        ab_hooks=[dict(kind='selected', label='Selected hook', text=hook['spoken'])],
                        final_script=text, best=dict(script=dict(final_script=text), assessment=dict(score=None, criteria=[], blockers=[])),
                        history=[], target_met=True, stop_reason='single_pass_complete', reference_ids=[]))
            jobs[sid] = state
            return route.fulfill(status=202, json=state)
        if path.startswith('/api/scripts/'):
            parts = path.split('/')
            sid = parts[3]
            if sid not in jobs:
                return route.continue_()
            if path.endswith('/draft'):
                if req.method == 'PUT':
                    drafts[sid] = req.post_data_json
                    return route.fulfill(json=dict(saved=True, score_status='Edited draft is unscored.'))
                if sid in drafts:
                    return route.fulfill(json=drafts[sid])
                return route.fulfill(status=404, json=dict(detail='No saved manual edits.'))
            if path.endswith('/export'):
                text = drafts.get(sid, jobs[sid]['result']['best']['script'])['final_script']
                return route.fulfill(content_type='text/plain', body=text)
            return route.fulfill(json=jobs[sid])
        return route.continue_()

    with sync_playwright() as p:
        browser = p.chromium.launch(channel='msedge', headless=True, args=['--disable-gpu'])
        page = browser.new_page(viewport=dict(width=1440, height=1000))
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/api/scripts**', handler)
        page.goto(BASE+'/writer')
        page.locator('#library .card').last.wait_for()
        assert page.locator('#advancedBrief').get_attribute('open') is None
        assert page.locator('#briefForm [required]').count() == 1
        output = ROOT/'results/quick-brief-browser'
        output.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(output/'intake-desktop.png'))
        page.locator('[name=topic]').fill('A funny notebook Reel for forgetful students. 80 blank pages.')
        page.locator('[name=guidelines]').fill('One actor. No invented product results.')
        page.locator('#sampleVideoUrls').fill('https://www.youtube.com/watch?v=abcdefghijk')
        page.locator('#hooksButton').click()
        page.wait_for_function("document.querySelectorAll('#hooks .hook').length===4")
        assert events == ['research', 'hooks'], events
        assert requests[-1]['brief']['require_viral_research'] is True
        assert requests[-1]['brief']['research_id'] in research_jobs
        assert requests[-1]['brief']['guidelines'] == 'One actor. No invented product results.'
        assert page.locator('#formatRecommendations button').count() == 1
        assert page.locator('#resultSection').is_hidden()
        page.locator('#hooks .hook').first.locator('summary').click()
        locked = 'My best ideas vanish before I find my keys.'
        page.get_by_role('textbox', name='Refine hook 1', exact=True).fill(locked)
        page.get_by_role('textbox', name='Refine concept 1', exact=True).fill('Catch an idea at the doorway using the pocket notebook.')
        page.locator('#hooks .hook').first.get_by_role('button', name='Build with my refinements').click()
        page.wait_for_function("document.getElementById('status').textContent==='Script ready'")
        assert events == ['research', 'hooks', 'script'], events
        assert requests[-1]['selected_hook']['spoken'] == locked
        assert page.locator('#finalScript').input_value().splitlines()[0] == locked
        assert page.locator('#abHooks').inner_text() == locked
        text = page.locator('#finalScript').input_value()+' Keep this final thought.'
        page.locator('#finalScript').fill(text)
        page.locator('#saveDraft').click()
        page.wait_for_function("document.getElementById('editStatus').textContent.includes('unscored')")
        sid = page.evaluate('active')
        exported = page.evaluate('(url)=>fetch(url).then(r=>r.text())', BASE+'/api/scripts/'+sid+'/export')
        assert exported == text
        page.context.grant_permissions(['clipboard-read', 'clipboard-write'], origin=BASE)
        page.locator('#copyScript').click()
        page.wait_for_function("document.getElementById('editStatus').textContent==='Script copied.'")
        assert page.evaluate('navigator.clipboard.readText()').replace('\r\n', '\n') == text
        page.locator('#revisionNotes').fill('Make the ending funnier.')
        page.locator('#applyChanges').click()
        page.wait_for_function("document.getElementById('finalScript').value.includes('ending is now funnier')")
        assert requests[-1]['selected_hook']['spoken'] == locked
        assert requests[-1]['previous_script']['final_script'] == text
        assert events.count('research') == 1, events
        assert page.locator('#finalScript').input_value().splitlines()[0] == locked
        page.screenshot(path=str(output/'script-desktop.png'))
        page.set_viewport_size(dict(width=390, height=844))
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert page.locator('#finalScript').evaluate('(e)=>e.scrollHeight<=e.clientHeight+2')
        page.screenshot(path=str(output/'script-mobile.png'), full_page=True)
        # Explicit writer selection selects its research backend as well.
        page.locator('#advancedBrief > summary').click()
        for backend in ('groq','mistral'):
            before=len(requests)
            page.locator('#writerBackend').select_option(backend)
            page.locator('[name=topic]').fill('A fresh '+backend+' notebook concept.')
            page.locator('#hooksButton').click()
            page.wait_for_function("([count,backend])=>!document.getElementById('hooksSection').hidden&&current?.brief?.writer_backend===backend",arg=[before,backend])
            assert len(requests)==before+1
            assert requests[-1]['brief']['writer_backend']==backend
            rid=requests[-1]['brief']['research_id']
            assert research_jobs[rid]['brief']['analysis_backend']==backend
            assert page.locator('#hooks .hook').count()==4
            assert backend in page.locator('#researchHeading').inner_text().lower()
        # A changed brief must run fresh research, and failure must stop writing.
        fail_research = True
        count = len(requests)
        page.locator('[name=topic]').fill('An entirely different coffee concept.')
        page.locator('#hooksButton').click()
        page.wait_for_function("document.getElementById('status').textContent.includes('No videos with verified')")
        assert len(requests) == count
        assert events.count('research') == 4
        assert not page.locator('#hooksButton').is_disabled()
        page.locator('#requireResearch').uncheck()
        page.locator('#hooksButton').click()
        page.wait_for_function("current?.brief?.require_viral_research === false")
        assert requests[-1]['brief']['research_id'] == ''
        assert events.count('research') == 4
        assert not errors, errors
        browser.close()
    print(json.dumps(dict(required_fields=1, four_concepts=True, research_before_writing=True,
        selected_hook_preserved=True, revisions=True, save_copy_export=True,
        stale_research_rejected=True, research_failure_blocks_writing=True,
        mobile_overflow=False, browser_errors=errors)))


if __name__ == '__main__':
    main()
