/* WhatsApp Chat-to-Invoice — standalone static dashboard.
 * Storage: localStorage (works offline). Optional backend URL in Settings
 * for the live Python backend (webhook / AI parse / accounting pushes).
 */
'use strict';

/* ---------------- helpers ---------------- */
const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => [...(r || document).querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const uid = () => (crypto.randomUUID ? crypto.randomUUID() : 'id-' + Date.now() + '-' + Math.random().toString(36).slice(2));
const todayISO = () => new Date().toISOString().slice(0, 10);
const r2 = (n) => Math.round((Number(n) || 0) * 100) / 100;

function toast(msg) {
  const t = $('#toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(t._h); t._h = setTimeout(() => (t.hidden = true), 3000);
}

/* ---------------- store ---------------- */
const LS_KEY = 'wa_invoice_v1';
const store = {
  data: null,
  load() {
    try { this.data = JSON.parse(localStorage.getItem(LS_KEY)) || null; } catch { this.data = null; }
    if (!this.data) {
      this.data = {
        settings: { business: 'My Business', address: '', currency: '₹', taxPct: 0, prefix: 'INV', backendUrl: '', seq: 1 },
        invoices: [],           // {id,number,date,name,phone,items:[{desc,qty,price}],taxPct,notes,subtotal,tax,total,status,source,createdAt,paidAt,sync:{quickbooks,xero}}
        qb: { clientId: '', clientSecret: '', realm: '' },
        xero: { clientId: '', clientSecret: '', tenant: '' },
      };
      this.save();
    }
    return this.data;
  },
  save() { try { localStorage.setItem(LS_KEY, JSON.stringify(this.data)); } catch (e) { toast('Storage full — export your data!'); } },
  reset() { localStorage.removeItem(LS_KEY); this.load(); },
};
const DB = () => store.data;

/* ---------------- invoice engine ---------------- */
function totals(items, taxPct) {
  const subtotal = r2(items.reduce((a, it) => a + r2(it.qty) * r2(it.price), 0));
  const tax = r2(subtotal * (Number(taxPct) || 0) / 100);
  return { subtotal, tax, total: r2(subtotal + tax) };
}
function nextNumber() {
  const s = DB().settings;
  const n = String(s.seq).padStart(4, '0');
  return `${s.prefix || 'INV'}-${new Date().getFullYear()}-${n}`;
}
function createInvoice({ number, date, name, phone, items, taxPct, notes, source }) {
  const clean = items
    .map((it) => ({ desc: String(it.desc || '').trim(), qty: r2(it.qty), price: r2(it.price) }))
    .filter((it) => it.desc && it.qty > 0 && it.price >= 0);
  if (!name.trim()) throw new Error('Customer name is required.');
  if (!clean.length) throw new Error('Add at least one line item.');
  const t = totals(clean, taxPct);
  const s = DB().settings;
  const inv = {
    id: uid(), number: number || nextNumber(), date: date || todayISO(),
    name: name.trim(), phone: (phone || '').trim(), items: clean,
    taxPct: Number(taxPct) || 0, notes: (notes || '').trim(),
    ...t, status: 'draft', source: source || 'manual',
    createdAt: new Date().toISOString(), paidAt: null,
    sync: { quickbooks: 'not_configured', xero: 'not_configured' },
  };
  DB().invoices.unshift(inv);
  if (!number) s.seq += 1;
  store.save();
  return inv;
}
function getInvoice(id) { return DB().invoices.find((i) => i.id === id); }
function setStatus(id, status) {
  const inv = getInvoice(id); if (!inv) return;
  inv.status = status;
  inv.paidAt = status === 'paid' ? new Date().toISOString() : (status === 'draft' ? null : inv.paidAt);
  store.save(); renderAll();
}
function deleteInvoice(id) {
  const inv = getInvoice(id); if (!inv) return;
  if (!confirm(`Delete invoice ${inv.number} (${inv.name})? This cannot be undone.`)) return;
  DB().invoices = DB().invoices.filter((i) => i.id !== id);
  store.save(); closeModal(); renderAll(); toast('Invoice deleted.');
}
function money(n) { return (DB().settings.currency || '₹') + ' ' + Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }

/* ---------------- customers (auto-built) ---------------- */
function customers() {
  const map = new Map();
  for (const inv of DB().invoices) {
    const key = (inv.phone || '').replace(/\D/g, '') || inv.name.toLowerCase();
    if (!map.has(key)) map.set(key, { name: inv.name, phone: inv.phone, count: 0, billed: 0, paid: 0, last: '' });
    const c = map.get(key);
    if (inv.name && c.name === '(unknown)') c.name = inv.name;
    c.count += 1; c.billed = r2(c.billed + inv.total);
    if (inv.status === 'paid') c.paid = r2(c.paid + inv.total);
    if (!c.last || inv.date > c.last) c.last = inv.date;
    if (!c.phone && inv.phone) c.phone = inv.phone;
  }
  return [...map.values()].sort((a, b) => b.billed - a.billed);
}

/* ---------------- revenue ---------------- */
function revenueStats() {
  const invs = DB().invoices;
  const paid = invs.filter((i) => i.status === 'paid');
  const sent = invs.filter((i) => i.status === 'sent');
  const draft = invs.filter((i) => i.status === 'draft');
  const paidTotal = r2(paid.reduce((a, i) => a + i.total, 0));
  const outstanding = r2(sent.reduce((a, i) => a + i.total, 0));
  const months = [];
  const now = new Date();
  for (let k = 5; k >= 0; k--) {
    const d = new Date(now.getFullYear(), now.getMonth() - k, 1);
    const key = d.toISOString().slice(0, 7);
    const label = d.toLocaleString('en', { month: 'short' });
    const total = r2(paid.filter((i) => (i.date || '').slice(0, 7) === key).reduce((a, i) => a + i.total, 0));
    months.push({ key, label, total });
  }
  return {
    paidTotal, outstanding,
    invoiceCount: invs.length, draftCount: draft.length, customerCount: customers().length,
    avg: invs.length ? r2(paidTotal / Math.max(1, paid.length)) : 0,
    months, maxMonth: Math.max(1, ...months.map((m) => m.total)),
  };
}

/* ---------------- WhatsApp chat parser (client-side, no backend needed) ----------------
 * Understands patterns like:
 *   "Hi I am Rahul Sharma"          -> customer
 *   "2x paneer tikka @ 250"         -> qty 2, "paneer tikka", 250
 *   "2 x paracetamol @45"           -> qty 2, "paracetamol", 45
 *   "3x naan 60 each"               -> qty 3, "naan", 60
 *   "paneer tikka 2 x 250"          -> qty 2, "paneer tikka", 250
 *   "1 naan - 60" / "naan: 60"      -> qty 1
 *   "₹250" / "Rs. 250" / "$5"      -> currency symbols stripped
 *   "GST 5%" / "tax 18%"           -> tax %
 *   "98765 43210"                   -> phone
 */
function titleCase(s) {
  return s.toLowerCase().replace(/(^|[\s.'-])([a-z])/g, (m, p1, p2) => p1 + p2.toUpperCase());
}
function cleanDesc(s) {
  return titleCase(s.replace(/\s+/g, ' ').replace(/[.,;:\-–@]+$/g, '').trim());
}
function detectCurrency(text) {
  if (/₹|rs\.?|inr/i.test(text)) return '₹';
  if (/\$/.test(text)) return '$';
  if (/€/.test(text)) return '€';
  if (/£/.test(text)) return '£';
  return null;
}

const NAME_RES = [
  /^(?:hi|hello|hey|dear)[,.\s]*(?:i am|i'm|this is|my name is)\s+([a-z][a-z .'\-]{1,50})/i,
  /^(?:i am|i'm|this is|my name is)\s+([a-z][a-z .'\-]{1,50})/i,
  /(?:customer|buyer)\s*name\s*[:\-]\s*(.+)/i,
  /^name\s*[:\-]\s*(.+)/i,
];
const NAME_BLACKLIST = /order|invoice|bill|here|ready|done|cancel/i;

function tryItemLine(line) {
  const cur = '(?:₹|rs\\.?|inr|\\$|€|£)?';
  // A: "2x paneer tikka @ 250" | "2 x paracetamol @45" | "3x naan 60 each"
  let m = line.match(new RegExp(`^(\\d+(?:\\.\\d+)?)\\s*[x×]\\s*(.+?)\\s*(?:@|at|${cur})?\\s*(\\d+(?:\\.\\d{1,2})?)\\s*(?:each|per(?:\\s+piece)?)?$`, 'i'));
  if (m && !/^[@\d]/.test(m[2])) return { desc: cleanDesc(m[2]), qty: Number(m[1]), price: Number(m[3]) };
  // B: "paneer tikka 2 x 250"
  m = line.match(new RegExp(`^(.+?)\\s+(\\d+(?:\\.\\d+)?)\\s*[x×]\\s*${cur}\\s*(\\d+(?:\\.\\d{1,2})?)$`, 'i'));
  if (m) return { desc: cleanDesc(m[1]), qty: Number(m[2]), price: Number(m[3]) };
  // C: "2 naan @ 60" (qty first, no x)
  m = line.match(new RegExp(`^(\\d+(?:\\.\\d+)?)\\s+([a-z][a-z .'\-]*)\\s+@\\s*${cur}\\s*(\\d+(?:\\.\\d{1,2})?)$`, 'i'));
  if (m) return { desc: cleanDesc(m[2]), qty: Number(m[1]), price: Number(m[3]) };
  // C2: "1 raita 40" (qty first, no x/@)
  m = line.match(new RegExp(`^(\\d+(?:\\.\\d+)?)\\s+([a-z][a-z .'\-]*?)\\s+${cur}\\s*(\\d+(?:\\.\\d{1,2})?)$`, 'i'));
  if (m && !/^(total|subtotal|grand)/i.test(m[2])) return { desc: cleanDesc(m[2]), qty: Number(m[1]), price: Number(m[3]) };
  // D: "1 naan - 60" | "naan: 60" | "naan @ 60" (qty 1)
  m = line.match(new RegExp(`^([a-z][a-z .'\-]*)\\s*[-–:@]\\s*${cur}\\s*(\\d+(?:\\.\\d{1,2})?)$`, 'i'));
  if (m && !/^(total|subtotal|grand)/i.test(m[1])) return { desc: cleanDesc(m[1]), qty: 1, price: Number(m[2]) };
  // D2: "1 naan - 60" (qty first, dash separator, no x)
  m = line.match(new RegExp(`^(\\d+(?:\\.\\d+)?)\\s+([a-z][a-z .'\-]*?)\\s*[-–:@]\\s*${cur}\\s*(\\d+(?:\\.\\d{1,2})?)$`, 'i'));
  if (m) return { desc: cleanDesc(m[2]), qty: Number(m[1]), price: Number(m[3]) };
  // F: "Rs. 50 delivery charge" (currency first)
  m = line.match(new RegExp(`^(?:₹|rs\\.?|inr|\\$|€|£)\\s*(\\d+(?:\\.\\d{1,2})?)\\s+([a-z][a-z .'\-]*)$`, 'i'));
  if (m) return { desc: cleanDesc(m[2]), qty: 1, price: Number(m[1]) };
  // E: "paneer tikka 250" (qty 1, trailing price)
  m = line.match(new RegExp(`^([a-z][a-z .'\-]*?)\\s+${cur}\\s*(\\d+(?:\\.\\d{1,2})?)$`, 'i'));
  if (m && !/^(total|subtotal|grand|tax|gst|delivery)/i.test(m[1]) && m[1].trim().length > 1)
    return { desc: cleanDesc(m[1]), qty: 1, price: Number(m[2]) };
  return null;
}

function parseChat(text) {
  const result = { customer: '', phone: '', taxPct: 0, items: [], skipped: [], currency: detectCurrency(text) };
  for (const raw of String(text || '').split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    // customer name
    if (!result.customer) {
      let found = false;
      for (const re of NAME_RES) {
        const m = line.match(re);
        if (m && !NAME_BLACKLIST.test(m[1])) { result.customer = cleanDesc(m[1]); found = true; break; }
      }
      if (found) continue;
    }
    // tax
    const tm = line.match(/(?:gst|tax|vat)\s*(?:@|:)?\s*(\d+(?:\.\d+)?)\s*%/i);
    if (tm) { result.taxPct = Number(tm[1]); continue; }
    // phone (10+ digits, not a price)
    const pm = line.match(/(\+?\d[\d\s\-()]{8,17}\d)/);
    if (!result.phone && pm && pm[1].replace(/\D/g, '').length >= 10 && !/^0+$/.test(pm[1])) {
      result.phone = pm[1].replace(/[^\d+]/g, ''); continue;
    }
    // totals the parser computes itself — skip
    if (/^(sub\s*total|grand\s*total|total(\s+amount)?|amount\s+due)\b/i.test(line)) continue;
    // item?
    const it = tryItemLine(line);
    if (it && it.qty > 0 && it.price >= 0 && it.qty <= 100000) { result.items.push(it); continue; }
    // greetings / filler
    if (/^(hi|hello|hey|thanks|thank you|please|ok|okay|sure|yes|no)[.!,\s]*$/i.test(line)) continue;
    result.skipped.push(line);
  }
  return result;
}

/* ---------------- tabs ---------------- */
function goto(tab) {
  $$('#tabs .tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  $$('main .panel').forEach((p) => p.classList.toggle('active', p.id === 'tab-' + tab));
  if (tab === 'new') resetNewForm();
}
$$('#tabs .tab').forEach((b) => b.addEventListener('click', () => goto(b.dataset.tab)));
document.addEventListener('click', (e) => {
  const g = e.target.closest('[data-goto]');
  if (g) goto(g.dataset.goto);
  if (e.target.closest('[data-close-modal]')) closeModal();
});

/* ---------------- overview ---------------- */
function renderOverview() {
  const st = revenueStats();
  const cur = DB().settings.currency || '₹';
  $('#statGrid').innerHTML = `
    <div class="stat green"><div class="n">${cur} ${st.paidTotal.toLocaleString('en-IN')}</div><div class="l">Revenue collected</div></div>
    <div class="stat amber"><div class="n">${cur} ${st.outstanding.toLocaleString('en-IN')}</div><div class="l">Outstanding (sent, unpaid)</div></div>
    <div class="stat blue"><div class="n">${st.invoiceCount}</div><div class="l">Invoices · ${st.draftCount} drafts</div></div>
    <div class="stat gray"><div class="n">${st.customerCount}</div><div class="l">Customers</div></div>`;
  $('#revBars').innerHTML = st.months.map((m) => `
    <div class="bar"><div class="val">${m.total ? cur + ' ' + m.total.toLocaleString('en-IN') : ''}</div>
    <div class="col" style="height:${Math.max(3, (m.total / st.maxMonth) * 120)}px"></div>
    <div class="lbl">${m.label}</div></div>`).join('');
  const recent = DB().invoices.slice(0, 6);
  $('#recentList').innerHTML = recent.map((i) => `
    <div class="list-item">
      <span class="pill ${i.status}">${i.status}</span>
      <div class="grow"><div class="t">${esc(i.number)} — ${esc(i.name)}</div>
      <div class="s">${esc(i.date)} · ${i.items.length} item(s)</div></div>
      <div class="t">${money(i.total)}</div>
      <button class="btn small" onclick="viewInvoice('${i.id}')">View</button>
    </div>`).join('') || '<p class="muted">No invoices yet — create one manually or parse a chat.</p>';
  $('#countInvoices').textContent = DB().invoices.length || '';
}

/* ---------------- invoices table ---------------- */
function renderInvoices() {
  const q = ($('#invSearch').value || '').toLowerCase();
  const f = $('#invFilter').value;
  const rows = DB().invoices.filter((i) =>
    (f === 'all' || i.status === f) &&
    (!q || i.number.toLowerCase().includes(q) || i.name.toLowerCase().includes(q) || (i.phone || '').includes(q)));
  $('#invRows').innerHTML = rows.map((i) => `
    <tr>
      <td><button class="linklike" onclick="viewInvoice('${i.id}')">${esc(i.number)}</button></td>
      <td>${esc(i.date)}</td>
      <td>${esc(i.name)}<div class="muted small">${esc(i.phone || '')}</div></td>
      <td class="num">${money(i.total)}</td>
      <td><span class="pill ${i.status}">${i.status}</span></td>
      <td><span class="pill ${i.source}">${i.source === 'chat' ? 'chat' : 'manual'}</span></td>
      <td style="white-space:nowrap">
        <button class="btn small" onclick="viewInvoice('${i.id}')">View</button>
        ${i.status === 'draft' ? `<button class="btn small" onclick="setStatus('${i.id}','sent')">Mark sent</button>` : ''}
        ${i.status !== 'paid' ? `<button class="btn small" onclick="setStatus('${i.id}','paid')">Mark paid</button>` : ''}
      </td>
    </tr>`).join('') || '<tr><td colspan="7" class="muted" style="text-align:center;padding:22px">No invoices match.</td></tr>';
}
$('#invSearch').addEventListener('input', renderInvoices);
$('#invFilter').addEventListener('change', renderInvoices);

/* ---------------- invoice modal + print ---------------- */
let modalId = null;
function invoiceDocHTML(inv) {
  const s = DB().settings;
  return `<div class="inv-doc">
    <div class="inv-head">
      <div><div class="inv-biz">${esc(s.business || 'My Business')}</div><div class="meta">${esc(s.address || '')}</div></div>
      <div><div class="inv-title">INVOICE</div><div class="meta r">${esc(inv.number)}<br>${esc(inv.date)}</div></div>
    </div>
    <div class="billto"><b>Bill to:</b> ${esc(inv.name)}${inv.phone ? ' · ' + esc(inv.phone) : ''}</div>
    <table><thead><tr><th>Item</th><th class="r">Qty</th><th class="r">Price</th><th class="r">Amount</th></tr></thead>
    <tbody>${inv.items.map((it) => `<tr><td>${esc(it.desc)}</td><td class="r">${it.qty}</td><td class="r">${money(it.price)}</td><td class="r">${money(r2(it.qty * it.price))}</td></tr>`).join('')}</tbody></table>
    <div style="text-align:right">
      <div class="meta">Subtotal: ${money(inv.subtotal)}</div>
      <div class="meta">Tax (${inv.taxPct}%): ${money(inv.tax)}</div>
      <div class="tot">Total: ${money(inv.total)}</div>
    </div>
    ${inv.notes ? `<p class="meta">Notes: ${esc(inv.notes)}</p>` : ''}
    <p class="meta">Status: ${esc(inv.status.toUpperCase())}${inv.paidAt ? ' · Paid ' + esc(inv.paidAt.slice(0, 10)) : ''} · Generated via WhatsApp Chat-to-Invoice</p>
  </div>`;
}
window.viewInvoice = (id) => {
  const inv = getInvoice(id); if (!inv) return;
  modalId = id;
  $('#invModalTitle').textContent = inv.number;
  $('#invModalBody').innerHTML = invoiceDocHTML(inv) + `
    <div class="muted small" style="margin-top:8px">Sync: QuickBooks <b>${esc(inv.sync.quickbooks)}</b> · Xero <b>${esc(inv.sync.xero)}</b></div>`;
  $('#invModalPaid').style.display = inv.status === 'paid' ? 'none' : '';
  $('#invModal').hidden = false;
};
function closeModal() { $('#invModal').hidden = true; modalId = null; }
$('#invModalPrint').onclick = () => { if (modalId) printInvoice(getInvoice(modalId)); };
$('#invModalPaid').onclick = () => { if (modalId) { setStatus(modalId, 'paid'); closeModal(); } };
$('#invModalDelete').onclick = () => { if (modalId) deleteInvoice(modalId); };
$('#invModal').addEventListener('click', (e) => { if (e.target.id === 'invModal') closeModal(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });

function printInvoice(inv) {
  if (!inv) return;
  $('#printArea').innerHTML = invoiceDocHTML(inv);
  window.print();
}

/* ---------------- new invoice form ---------------- */
function newItemRow(desc = '', qty = 1, price = 0) {
  const div = document.createElement('div');
  div.className = 'li-row';
  div.innerHTML = `
    <input class="input li-desc" placeholder="Item description" value="${esc(desc)}">
    <input class="input li-qty" type="number" min="0" step="0.01" value="${qty}">
    <input class="input li-price" type="number" min="0" step="0.01" value="${price}">
    <div class="li-amt muted" style="text-align:right">—</div>
    <button class="icon-btn li-del" title="Remove">✕</button>`;
  div.querySelector('.li-del').onclick = () => { div.remove(); updateNewPreview(); };
  div.querySelectorAll('input').forEach((i) => i.addEventListener('input', updateNewPreview));
  return div;
}
function readNewItems() {
  return $$('#niItems .li-row').map((row) => ({
    desc: $('.li-desc', row).value, qty: Number($('.li-qty', row).value), price: Number($('.li-price', row).value),
  }));
}
function updateNewPreview() {
  const items = readNewItems().filter((it) => it.desc.trim());
  const taxPct = Number($('#niTax').value) || 0;
  items.forEach((it, k) => {
    const amt = $$('#niItems .li-amt')[k];
    if (amt) amt.textContent = money(r2(it.qty * it.price));
  });
  const t = totals(items, taxPct);
  $('#niPreview').innerHTML = `
    <b>${esc($('#niNumber').value || '(auto)')}</b> · ${esc($('#niDate').value || '')}<br>
    ${esc($('#niName').value || '(customer)')}<br><br>
    ${items.map((it) => `${esc(it.desc)} × ${it.qty} = ${money(r2(it.qty * it.price))}`).join('<br>') || '<span class="muted">No items yet</span>'}
    <div class="totals" style="margin-top:8px">Subtotal ${money(t.subtotal)}<br>Tax ${money(t.tax)}<br><span class="grand">Total ${money(t.total)}</span></div>`;
}
function resetNewForm() {
  const s = DB().settings;
  const num = $('#niNumber');
  num.value = nextNumber();
  num.dataset.auto = '1';
  num.oninput = () => { num.dataset.auto = num.value.trim() === nextNumber() ? '1' : '0'; updateNewPreview(); };
  $('#niDate').value = todayISO();
  $('#niName').value = ''; $('#niPhone').value = '';
  $('#niTax').value = s.taxPct || 0; $('#niNotes').value = '';
  $('#niItems').innerHTML = '';
  $('#niItems').append(newItemRow(), newItemRow(), newItemRow());
  updateNewPreview();
}
$('#niAddItem').onclick = () => { $('#niItems').append(newItemRow()); };
['niDate', 'niName', 'niTax'].forEach((id) => $('#' + id).addEventListener('input', updateNewPreview));
$('#niClear').onclick = resetNewForm;
$('#niSave').onclick = () => {
  try {
    const useAuto = $('#niNumber').dataset.auto === '1';
    const inv = createInvoice({
      number: useAuto ? '' : $('#niNumber').value.trim(), date: $('#niDate').value,
      name: $('#niName').value, phone: $('#niPhone').value,
      items: readNewItems(), taxPct: $('#niTax').value, notes: $('#niNotes').value, source: 'manual',
    });
    toast(`Invoice ${inv.number} saved as draft.`);
    resetNewForm(); renderAll(); viewInvoice(inv.id);
  } catch (e) { toast(e.message); }
};
$('#niPrint').onclick = () => {
  const items = readNewItems().filter((it) => it.desc.trim());
  if (!items.length) return toast('Add items first.');
  const t = totals(items, Number($('#niTax').value) || 0);
  printInvoice({ number: $('#niNumber').value || nextNumber(), date: $('#niDate').value || todayISO(),
    name: $('#niName').value || '(customer)', phone: $('#niPhone').value, items, taxPct: Number($('#niTax').value) || 0,
    notes: $('#niNotes').value, ...t, status: 'draft', paidAt: null });
};

/* ---------------- chat parser UI ---------------- */
let parsedRows = [];
function pcItemRow(it, idx) {
  const div = document.createElement('div');
  div.className = 'li-row';
  div.innerHTML = `
    <input class="input pc-desc" value="${esc(it.desc)}">
    <input class="input pc-qty" type="number" min="0" step="0.01" value="${it.qty}">
    <input class="input pc-price" type="number" min="0" step="0.01" value="${it.price}">
    <div class="pc-amt muted" style="text-align:right">${money(r2(it.qty * it.price))}</div>
    <button class="icon-btn pc-del" title="Remove">✕</button>`;
  div.querySelector('.pc-del').onclick = () => { div.remove(); pcRecalc(); };
  div.querySelectorAll('input').forEach((i) => i.addEventListener('input', pcRecalc));
  return div;
}
function pcRecalc() {
  const items = $$('#pcItems .li-row').map((row) => ({
    desc: $('.pc-desc', row).value, qty: Number($('.pc-qty', row).value), price: Number($('.pc-price', row).value),
  }));
  items.forEach((it, k) => { const a = $$('#pcItems .pc-amt')[k]; if (a) a.textContent = money(r2(it.qty * it.price)); });
  const t = totals(items.filter((it) => it.desc.trim()), Number($('#pcTax').value) || 0);
  $('#pcTotals').innerHTML = `Subtotal ${money(t.subtotal)}<br>Tax ${money(t.tax)}<br><span class="grand">Total ${money(t.total)}</span>`;
  $('#pcCreate').disabled = !items.some((it) => it.desc.trim());
  return items;
}
$('#pcParse').onclick = () => {
  const p = parseChat($('#pcText').value);
  $('#pcName').value = p.customer || '';
  $('#pcPhone').value = p.phone || '';
  $('#pcTax').value = p.taxPct || DB().settings.taxPct || 0;
  if (p.currency && !$('#sCur').value) { /* currency hint only */ }
  $('#pcItems').innerHTML = '';
  p.items.forEach((it) => $('#pcItems').append(pcItemRow(it)));
  $('#pcSkipped').innerHTML = p.skipped.length
    ? `<b>Couldn't parse (${p.skipped.length} line${p.skipped.length > 1 ? 's' : ''}):</b>` +
      p.skipped.map((l) => `<div class="skip">${esc(l)}</div>`).join('') : '';
  pcRecalc();
  toast(p.items.length ? `Parsed ${p.items.length} item(s).` : 'No items found — check the format hints.');
};
$('#pcTax').addEventListener('input', pcRecalc);
$('#pcExample').onclick = () => {
  $('#pcText').value = 'Hi I am Rahul Sharma\n2x paneer tikka @ 250\n1 naan - 60\n3x gulab jamun 40 each\nGST 5%';
  $('#pcParse').click();
};
$('#pcCreate').onclick = () => {
  try {
    const inv = createInvoice({
      name: $('#pcName').value, phone: $('#pcPhone').value,
      items: pcRecalc(), taxPct: $('#pcTax').value,
      notes: 'Created from WhatsApp chat parse.', source: 'chat',
    });
    toast(`Draft ${inv.number} created from chat.`);
    renderAll(); goto('invoices'); viewInvoice(inv.id);
  } catch (e) { toast(e.message); }
};

/* ---------------- customers ---------------- */
function renderCustomers() {
  const cs = customers();
  $('#custRows').innerHTML = cs.map((c) => `
    <tr><td><b>${esc(c.name || '(unknown)')}</b></td><td>${esc(c.phone || '—')}</td>
    <td class="num">${c.count}</td><td class="num">${money(c.billed)}</td><td class="num">${money(c.paid)}</td>
    <td>${esc(c.last || '—')}</td>
    <td><button class="btn small danger-ghost" onclick="deleteCustomer('${esc(c.phone || c.name)}')">Remove</button></td></tr>`
  ).join('') || '<tr><td colspan="7" class="muted" style="text-align:center;padding:22px">No customers yet — they are created automatically from invoices.</td></tr>';
}
window.deleteCustomer = (key) => {
  const k = key.replace(/\D/g, '');
  const mine = DB().invoices.filter((i) => ((i.phone || '').replace(/\D/g, '') || i.name.toLowerCase()) === (k || key.toLowerCase()));
  if (!mine.length) return;
  if (!confirm(`Remove customer "${mine[0].name}" and delete their ${mine.length} invoice(s)?`)) return;
  const ids = new Set(mine.map((i) => i.id));
  DB().invoices = DB().invoices.filter((i) => !ids.has(i.id));
  store.save(); renderAll(); toast('Customer removed.');
};

/* ---------------- integrations ---------------- */
function keyLooksValid(v, min) { return typeof v === 'string' && v.trim().length >= min && !/\s/.test(v.trim()); }
function renderIntegrationState() {
  const qbOk = keyLooksValid(DB().qb.clientId, 8) && keyLooksValid(DB().qb.clientSecret, 12);
  const xOk = keyLooksValid(DB().xero.clientId, 8) && keyLooksValid(DB().xero.clientSecret, 12);
  const qbP = $('#qbPill'), xP = $('#xeroPill');
  qbP.textContent = qbOk ? 'Keys saved · not live' : 'Not connected';
  qbP.classList.toggle('warn', qbOk); qbP.classList.remove('on');
  xP.textContent = xOk ? 'Keys saved · not live' : 'Not connected';
  xP.classList.toggle('warn', xOk); xP.classList.remove('on');
  if (!$('#qbClientId').value) $('#qbClientId').value = DB().qb.clientId || '';
  if (!$('#qbRealm').value) $('#qbRealm').value = DB().qb.realm || '';
  if (!$('#xeroClientId').value) $('#xeroClientId').value = DB().xero.clientId || '';
  if (!$('#xeroTenant').value) $('#xeroTenant').value = DB().xero.tenant || '';
}
function syncPreviewPayload(target) {
  const draft = DB().invoices.find((i) => i.status === 'draft') || DB().invoices[0];
  return {
    target,
    mode: 'demo — connect your keys & deploy the backend to go live',
    would_sync: draft ? {
      invoice_number: draft.number, customer: draft.name, date: draft.date,
      line_items: draft.items.length, total: draft.total,
      currency: DB().settings.currency || '₹',
    } : 'no invoices yet — create one first',
  };
}
function testConn(which) {
  const cfg = which === 'qb' ? DB().qb : DB().xero;
  const out = which === 'qb' ? $('#qbOut') : $('#xeroOut');
  const name = which === 'qb' ? 'QuickBooks Online' : 'Xero';
  out.hidden = false;
  const idOk = keyLooksValid(cfg.clientId, 8), secOk = keyLooksValid(cfg.clientSecret, 12);
  if (!idOk || !secOk) {
    out.className = 'test-out bad';
    out.innerHTML = `<b>❌ ${esc(name)} — key format invalid.</b><br>
      Client ID: ${idOk ? '✅ looks valid' : '❌ must be at least 8 characters, no spaces'}<br>
      Client secret: ${secOk ? '✅ looks valid' : '❌ must be at least 12 characters, no spaces'}<br>
      <span class="muted">This is a local format check only — real OAuth verification happens via the backend.</span>`;
    return;
  }
  out.className = 'test-out ok';
  out.innerHTML = `<b>✅ ${esc(name)} — keys look valid (local format check).</b><br>
    <span class="muted">Demo mode: with these keys saved, the backend OAuth flow can be completed. Here is what the next sync would push:</span>
    <pre>${esc(JSON.stringify(syncPreviewPayload(name), null, 2))}</pre>
    <span class="muted">To go live: deploy <code>../backend</code> and complete OAuth at <code>/api/integrations/${which === 'qb' ? 'quickbooks' : 'xero'}/authorize</code>, then store the refresh token server-side.</span>`;
}
['qb', 'xero'].forEach((w) => {
  $('#' + w + 'Save').onclick = () => {
    DB()[w] = {
      clientId: $('#' + w + 'ClientId').value.trim(),
      clientSecret: $('#' + w + 'ClientSecret').value,
      realm: w === 'qb' ? $('#qbRealm').value.trim() : undefined,
      tenant: w === 'xero' ? $('#xeroTenant').value.trim() : undefined,
    };
    store.save(); renderIntegrationState(); toast('Keys saved locally.');
  };
  $('#' + w + 'Clear').onclick = () => {
    DB()[w] = { clientId: '', clientSecret: '', realm: '', tenant: '' };
    $('#' + w + 'ClientId').value = ''; $('#' + w + 'ClientSecret').value = '';
    if (w === 'qb') $('#qbRealm').value = ''; else $('#xeroTenant').value = '';
    $('#' + w + 'Out').hidden = true;
    store.save(); renderIntegrationState(); toast('Keys removed.');
  };
  $('#' + w + 'Test').onclick = () => {
    // read current field values first (unsaved edits should still test)
    DB()[w].clientId = $('#' + w + 'ClientId').value.trim();
    DB()[w].clientSecret = $('#' + w + 'ClientSecret').value;
    testConn(w);
  };
});

/* ---------------- settings ---------------- */
function renderSettings() {
  const s = DB().settings;
  $('#sBiz').value = s.business || ''; $('#sAddr').value = s.address || '';
  $('#sCur').value = s.currency || '₹'; $('#sTax').value = s.taxPct || 0;
  $('#sPrefix').value = s.prefix || 'INV'; $('#sBackend').value = s.backendUrl || '';
}
$('#sSave').onclick = () => {
  Object.assign(DB().settings, {
    business: $('#sBiz').value.trim(), address: $('#sAddr').value.trim(),
    currency: $('#sCur').value.trim() || '₹', taxPct: Number($('#sTax').value) || 0,
    prefix: $('#sPrefix').value.trim() || 'INV',
  });
  store.save(); renderAll(); toast('Settings saved.');
};
$('#sBackendSave').onclick = () => {
  DB().settings.backendUrl = $('#sBackend').value.trim().replace(/\/+$/, '');
  store.save(); toast('Backend URL saved.');
};
$('#sBackendCheck').onclick = async () => {
  const url = ($('#sBackend').value || DB().settings.backendUrl || '').trim().replace(/\/+$/, '');
  const out = $('#backendOut'); out.hidden = false;
  if (!url) { out.className = 'test-out bad'; out.innerHTML = 'Enter a backend URL first.'; return; }
  out.className = 'test-out'; out.innerHTML = 'Checking…';
  try {
    const r = await fetch(url + '/api/settings', { mode: 'cors' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const j = await r.json();
    out.className = 'test-out ok';
    out.innerHTML = `<b>✅ Backend reachable.</b> <span class="muted">Credential status reported by server:</span><pre>${esc(JSON.stringify(j, null, 2))}</pre>`;
  } catch (e) {
    out.className = 'test-out bad';
    out.innerHTML = `<b>❌ Cannot reach backend.</b><br><span class="muted">${esc(e.message)} — check the URL and that the server allows CORS / is running.</span>`;
  }
};

/* ---------------- data export / import ---------------- */
$('#dExport').onclick = () => {
  const blob = new Blob([JSON.stringify(DB(), null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'whatsapp-invoice-backup-' + todayISO() + '.json';
  a.click(); URL.revokeObjectURL(a.href);
  toast('Backup downloaded.');
};
$('#dImportBtn').onclick = () => $('#dImport').click();
$('#dImport').addEventListener('change', (e) => {
  const f = e.target.files[0]; if (!f) return;
  const rd = new FileReader();
  rd.onload = () => {
    try {
      const j = JSON.parse(rd.result);
      if (!j || !Array.isArray(j.invoices) || !j.settings) throw new Error('bad file');
      store.data = j; store.save(); renderAll();
      toast(`Imported ${j.invoices.length} invoice(s).`);
    } catch { toast('Import failed — not a valid backup file.'); }
  };
  rd.readAsText(f); e.target.value = '';
});
$('#dClear').onclick = () => {
  if (!confirm('Delete ALL local invoices, customers and keys? Export a backup first!')) return;
  store.reset(); renderAll(); toast('All local data cleared.');
};

/* ---------------- boot ---------------- */
function renderAll() {
  renderOverview(); renderInvoices(); renderCustomers(); renderIntegrationState(); renderSettings();
}
store.load();
resetNewForm();
renderAll();
