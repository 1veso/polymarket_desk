// Headless Chrome via CDP: screenshots + overflow/consistency checks. Usage: node tools_shot.mjs <url> <out.png> <w> <h> [full]
import { spawn } from "node:child_process"; import fs from "node:fs";
const [url, out, w, h, full] = process.argv.slice(2);
const port = 9300 + Math.floor(Math.random() * 500);
const ch = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", `--remote-debugging-port=${port}`, `--user-data-dir=/tmp/pmshot-${port}`, "about:blank"], {stdio: "ignore"});
const sleep = ms => new Promise(r => setTimeout(r, ms));
let tabs; for (let i = 0; i < 50; i++) { try { tabs = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); if (tabs.length) break; } catch (e) {} await sleep(200); }
const tab = tabs.find(t => t.type === "page"); const ws = new WebSocket(tab.webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
let id = 0; const pend = {}; ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pend[d.id]) { pend[d.id](d.result ?? d); delete pend[d.id]; } };
const cmd = (method, params = {}) => new Promise(r => { const i = ++id; pend[i] = r; ws.send(JSON.stringify({id: i, method, params})); });
const mobile = +w < 600;
await cmd("Emulation.setDeviceMetricsOverride", {width: +w, height: +h, deviceScaleFactor: mobile ? 2 : 1, mobile});
if (mobile) await cmd("Emulation.setUserAgentOverride", {userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"});
await cmd("Page.enable"); await cmd("Runtime.enable");
await cmd("Page.navigate", {url}); await sleep(+(process.env.WAIT || 6000));
const ev = async e => (await cmd("Runtime.evaluate", {expression: e, returnByValue: true})).result.value;
const info = await ev(`(()=>{const de=document.documentElement;const wide=[...document.querySelectorAll('body *')].filter(el=>{const r=el.getBoundingClientRect();return r.right>innerWidth+1&&getComputedStyle(el).position!=='fixed'&&!el.closest('.ticker')}).slice(0,8).map(el=>el.tagName+'.'+el.className+'#'+el.id+' '+Math.round(el.getBoundingClientRect().right));
 return {innerWidth, scrollWidth:de.scrollWidth, bodyScroll:document.body.scrollWidth, overflow:de.scrollWidth>innerWidth, wide, height:de.scrollHeight,
 equity:document.getElementById('equity').textContent, epochNet:document.getElementById('epochNet').textContent.replace(/\\s+/g,' ').trim(), live:!document.getElementById('liveBadge').hidden,
 banners:document.getElementById('banners').textContent, conn:document.getElementById('connTxt').textContent, toasts:document.getElementById('toasts').children.length, log:document.getElementById('loglist').children.length,
 seen:(JSON.parse(localStorage.getItem('pmdesk.seen.v1')||'[]')).length, firstLog:(document.querySelector('#loglist li')||{}).textContent}})()`);
console.log(JSON.stringify(info, null, 1));
if (process.env.RELOAD) { await cmd("Page.reload"); await sleep(5000); console.log("after reload toasts:", await ev("document.getElementById('toasts').children.length")); }
let clip;
if (full) { clip = {x: 0, y: 0, width: +w, height: info.height, scale: 1}; }
const shot = await cmd("Page.captureScreenshot", full ? {format: "png", clip, captureBeyondViewport: true} : {format: "png"});
fs.writeFileSync(out, Buffer.from(shot.data, "base64"));
ws.close(); ch.kill(); await sleep(800); try { fs.rmSync(`/tmp/pmshot-${port}`, {recursive: true, force: true}); } catch (e) {} process.exit(0);
