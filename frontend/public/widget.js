/*!
 * TAX MIRROR chat widget — one script tag:
 *   <script src="https://YOUR-TAX-MIRROR-HOST/widget.js" data-lang="ar" data-position="left" async></script>
 * Options (data-*): lang = ar | en, position = left | right, label = custom button text.
 * Opens the chat in an iframe bubble (loaded on first open). The host page gets no access to the conversation
 * and the widget reads nothing from the host page. The host must be allowed to frame the app
 * (EMBED_ALLOWED_ORIGINS on the server).
 */
(function () {
  'use strict'
  if (window.__taxMirrorWidget) return
  var script = document.currentScript
  if (!script || !script.src) return
  window.__taxMirrorWidget = true

  var origin = new URL(script.src).origin
  var lang = script.getAttribute('data-lang') === 'en' ? 'en' : 'ar'
  var side = script.getAttribute('data-position') || (lang === 'ar' ? 'left' : 'right')
  side = side === 'right' ? 'right' : 'left'
  var T = {
    ar: { open: 'اسأل مساعد الضرائب', close: 'إغلاق المحادثة', title: 'مرآة الضرائب الذكية — مساعد استرشادي' },
    en: { open: 'Ask the tax assistant', close: 'Close the chat', title: 'TAX MIRROR — guidance assistant' },
  }[lang]
  var label = script.getAttribute('data-label') || T.open

  var host = document.createElement('div')
  host.setAttribute('data-tax-mirror-widget', '')
  var root = host.attachShadow ? host.attachShadow({ mode: 'open' }) : host
  var css =
    ':host{all:initial}' +
    '.btn{position:fixed;bottom:20px;' + side + ':20px;z-index:2147483646;display:flex;align-items:center;gap:8px;' +
    'min-height:56px;padding:0 18px 0 14px;border:0;border-radius:28px;background:#0b1f3a;color:#fff;cursor:pointer;' +
    'font:600 15px/1.2 Cairo,system-ui,"Segoe UI",Tahoma,sans-serif;box-shadow:0 8px 24px rgba(11,31,58,.35)}' +
    '.btn:focus-visible{outline:3px solid #d4a017;outline-offset:3px}' +
    '.btn svg{width:26px;height:26px;flex:none}' +
    '.panel{position:fixed;bottom:88px;' + side + ':20px;z-index:2147483647;width:min(410px,calc(100vw - 24px));' +
    'height:min(680px,calc(100vh - 110px));border-radius:18px;overflow:hidden;background:#f8fafc;' +
    'box-shadow:0 16px 48px rgba(11,31,58,.35);border:1px solid rgba(11,31,58,.15);display:none}' +
    '.panel.open{display:block}' +
    '.panel iframe{width:100%;height:100%;border:0;display:block}' +
    '@media (max-width:520px){.panel{inset:0;width:100vw;height:100dvh;border-radius:0;bottom:0}' +
    '.btn.hidden{display:none}}' +
    '@media (prefers-reduced-motion:no-preference){.panel.open{animation:tm-in .18s ease-out}}' +
    '@keyframes tm-in{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}'
  var style = document.createElement('style')
  style.textContent = css
  root.appendChild(style)

  var icon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
    'stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>' +
    '<path stroke="#14b8a6" d="m8 10 2.5 2.5L16 7"/></svg>'
  var closeIcon = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
    'aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>'

  var btn = document.createElement('button')
  btn.type = 'button'
  btn.className = 'btn'
  btn.setAttribute('aria-expanded', 'false')
  btn.setAttribute('aria-controls', 'tm-panel')
  btn.dir = lang === 'ar' ? 'rtl' : 'ltr'
  var panel = document.createElement('div')
  panel.className = 'panel'
  panel.id = 'tm-panel'
  panel.setAttribute('role', 'dialog')
  panel.setAttribute('aria-label', T.title)
  var frame = null

  function render(open) {
    btn.innerHTML = (open ? closeIcon : icon) + '<span></span>'
    btn.lastChild.textContent = open ? T.close : label
    btn.setAttribute('aria-expanded', String(open))
    btn.classList.toggle('hidden', open)
    panel.classList.toggle('open', open)
  }
  function open() {
    if (!frame) {
      frame = document.createElement('iframe')
      frame.title = T.title
      frame.src = origin + '/?embed=1&lang=' + lang
      frame.setAttribute('allow', 'microphone; camera')
      frame.setAttribute('referrerpolicy', 'strict-origin')
      panel.appendChild(frame)
    }
    render(true)
    frame.focus()
  }
  function close() {
    render(false)
    btn.focus()
  }
  btn.addEventListener('click', function () {
    if (panel.classList.contains('open')) close()
    else open()
  })
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && panel.classList.contains('open')) close()
  })
  // The embedded app asks to close (its own close button). Only messages from the app's origin are accepted.
  window.addEventListener('message', function (e) {
    if (e.origin === origin && e.data && e.data.type === 'tax-mirror:close') close()
  })

  render(false)
  root.appendChild(panel)
  root.appendChild(btn)
  ;(document.body || document.documentElement).appendChild(host)
})()
