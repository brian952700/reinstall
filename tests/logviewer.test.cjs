const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

function page() {
    const elements = new Map();
    function element() {
        return {
            children: [], style: {}, events: {}, textContent: '', scrollTop: 0, clientHeight: 600,
            appendChild(child) {
                if (child.fragment) {
                    for (const row of [...child.children]) this.appendChild(row);
                } else {
                    this.children.push(child);
                    child.parent = this;
                }
            },
            replaceChildren() { this.children = []; },
            remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); },
            get childElementCount() { return this.children.length; },
            get firstElementChild() { return this.children[0]; },
            get scrollHeight() { return this.children.length * 20; },
            addEventListener(name, callback) { this.events[name] = callback; },
            click() {},
        };
    }
    const sockets = [];
    const timers = new Map();
    let nextTimer = 0;
    const sandbox = {
        document: {
            body: { dataset: {} },
            getElementById(id) {
                if (!elements.has(id)) elements.set(id, element());
                return elements.get(id);
            },
            createElement: element,
            createDocumentFragment() { return { fragment: true, children: [], appendChild(row) { this.children.push(row); } }; },
        },
        window: { location: { href: 'http://example.invalid/view' }, addEventListener() {} },
        URL, Blob,
        setTimeout(callback) { const id = ++nextTimer; timers.set(id, callback); return id; },
        clearTimeout(id) { timers.delete(id); },
        WebSocket: class {
            constructor(url) { this.url = url; sockets.push(this); }
            close() { this.onclose?.(); }
        },
    };
    vm.createContext(sandbox);
    const html = fs.readFileSync(path.join(__dirname, '..', 'logviewer.html'), 'utf8');
    vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], sandbox);
    function send(text) { sockets.at(-1).onmessage({ data: text }); }
    function run(code) { return vm.runInContext(code, sandbox); }
    send('session\tsession-one');
    return { elements, sockets, send, run, timers };
}

test('large histories retain at most 2,000 DOM rows', () => {
    const p = page();
    for (let i = 1; i <= 20000; i++) p.send('line\t' + i + '\t' + 'x'.repeat(100));
    p.run('flushBuffer()');
    assert.equal(p.elements.get('log-container').childElementCount, 2000);
    assert.equal(p.timers.size, 0);
    assert.equal(p.run('cursor'), 20000);
});

test('reconnect URL resumes after the last record and duplicate records are ignored', () => {
    const p = page();
    p.send('line\t1\tone');
    p.send('cursor\t2');
    p.send('line\t3\tthree');
    p.send('line\t3\tduplicate');
    p.run('flushBuffer()');
    assert.equal(p.elements.get('log-container').childElementCount, 2);
    const url = new URL(p.run('connectionUrl()'));
    assert.equal(url.searchParams.get('cursor'), '3');
    assert.equal(url.searchParams.get('session'), 'session-one');
});

test('new installation session clears old cursors and pending rows', () => {
    const p = page();
    p.send('line\t10\told');
    p.send('session\tsession-two');
    p.send('line\t1\tnew');
    p.run('flushBuffer()');
    assert.equal(p.elements.get('log-container').children[0].textContent, 'new');
    assert.equal(p.run('cursor'), 1);
});

test('stage changes follow message order and recover from an earlier error', () => {
    const p = page();
    p.send('line\t1\t***** ERROR *****');
    p.send('line\t2\t***** START TRANS *****');
    p.send('line\t3\t***** DONE *****');
    assert.equal(p.run('document.body.dataset.state'), 'done');
});

test('scrolling upward suspends automatic following', () => {
    const p = page();
    const log = p.elements.get('log-container');
    for (let i = 1; i <= 200; i++) p.send('line\t' + i + '\trow');
    log.scrollTop = 0;
    log.events.scroll();
    p.send('line\t201\tnew');
    p.run('flushBuffer()');
    assert.equal(log.scrollTop, 0);
    p.elements.get('scroll-to-bottom').events.click();
    assert.equal(log.scrollTop, log.scrollHeight);
});

test('log text remains plain text and terminal escapes are removed', () => {
    const p = page();
    p.send('line\t1\t\x1b[31m<script>alert(1)</script>\x1b[0m');
    p.run('flushBuffer()');
    assert.equal(p.elements.get('log-container').children[0].textContent, '<script>alert(1)</script>');
});
