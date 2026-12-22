// Filter only the records returned by Flask. Never replace server-side authorization.
const fold = value => value.trim().toLocaleLowerCase('tr-TR');
for (const search of document.querySelectorAll('[data-filter]')) {
  const list = document.querySelector(search.dataset.filter);
  const keys = [...document.querySelectorAll('[data-key]')];
  const update = () => {
    let count = 0;
    for (const row of list.children) {
      row.hidden = !fold(row.dataset.search ?? row.textContent).includes(fold(search.value))
        || keys.some(k => k.value && row.dataset[k.dataset.key] !== k.value);
      if (!row.hidden) count++;
    }
    if (list.id === 'events') {
      document.getElementById('event-count').textContent = count + ' etkinlik';
    }
    document.querySelector('[data-empty]').hidden = count > 0;
  };
  search.addEventListener('input', update);
  keys.forEach(k => k.addEventListener('change', update));
  update();
  addEventListener('pageshow', update);  // the back button keeps the typed text
}

const cart = document.querySelector('#cart');
if (cart) {
  const quantities = [...document.querySelectorAll('[data-price]')];
  const money = new Intl.NumberFormat('tr-TR', {minimumFractionDigits:2, maximumFractionDigits:2});
  function updateCart() {
    let total = 0, count = 0;
    const lines = document.querySelector('#lines');
    lines.replaceChildren();
    for (const field of quantities) {
      const qty = field.valueAsNumber || 0;
      if (!qty || !field.validity.valid) continue;
      const amount = qty * Math.round(Number(field.dataset.price) * 100);
      total += amount;
      count += qty;
      const item = document.createElement('p');
      item.textContent = field.dataset.name + ' × ' + qty + ' · ' + money.format(amount / 100) + ' ₺';
      lines.append(item);
    }
    document.querySelector('#total').textContent = money.format(total / 100) + ' ₺';
    document.querySelector('#limit').textContent = count > 10 ? 'En fazla 10 bilet seçebilirsin.' : count + ' / 10 bilet seçildi';
    const submit = cart.querySelector('button');
    if (submit) submit.disabled = !count || count > 10 || quantities.some(q => !q.validity.valid);
  }
  for (const button of document.querySelectorAll('[data-step]')) {
    button.addEventListener('click', () => {
      const input = button.parentElement.querySelector('input');
      if (button.dataset.step === '1') input.stepUp(); else input.stepDown();
      updateCart();
    });
  }
  quantities.forEach(q => q.addEventListener('input',updateCart));
  window.addEventListener('pageshow',updateCart);
  updateCart();
}
for (const button of document.querySelectorAll('[data-copy]')) {
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      button.textContent = 'Kopyalandı';
    } catch { window.prompt('Bilet kodunu kopyala',button.dataset.copy); }
  });
}
for (const form of document.querySelectorAll('form[action$="/delete"], form[action$="/cancel"], form[action$="/refund"], form[action$="/suspend"], form[action$="/reject"], form[action$="/withdraw"]')) {
  if (!form.closest('.account-action') && !form.hasAttribute('onsubmit')) form.addEventListener('submit', e => {
    const action = e.submitter?.textContent.trim() || 'Onayla';
    const question = form.action.endsWith('/cancel')
      ? 'Etkinlik iptal edilecek ve ödenmiş siparişler iade edilecek. Onaylıyor musun?'
      : action + ' işlemini onaylıyor musun?';
    if (!window.confirm(question)) e.preventDefault();
  });
}
// Preserve column headings in the stacked mobile layout.
for (const table of document.querySelectorAll('table')) {
  if (!table.tHead || !table.tBodies.length) continue;
  const labels = [...table.tHead.rows[0].cells].map(c => c.textContent.trim());
  for (const row of table.tBodies[0].rows) {
    [...row.cells].forEach((cell,i) => {cell.dataset.label = labels[i] || '';});
  }
  table.classList.add('table');
}

// With JavaScript disabled, the same confirmation forms expand in place.
const modal = document.querySelector('#account-dialog');
if (modal?.showModal) {
  for (const item of document.querySelectorAll('.account-action')) {
    const trigger = item.querySelector('summary');
    const form = item.querySelector('form');
    const cancel = form.querySelector('[data-dismiss]');
    cancel.hidden = false;
    cancel.onclick = () => modal.close();
    trigger.onclick = event => {
      event.preventDefault();
      const heading = form.querySelector('h2');
      heading.id = 'account-title';
      modal.append(form);
      modal.onclose = () => {
        form.reset();
        heading.removeAttribute('id');
        item.append(form);
        trigger.focus();
      };
      modal.showModal();
      cancel.focus();
    };
  }
}

for (const field of document.querySelectorAll('input[type=password]')) {
  const wrap = document.createElement('div');
  wrap.className = 'secret';
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'btn';
  toggle.setAttribute('aria-controls',field.id);
  field.before(wrap);
  wrap.append(field,toggle);
  const update = () => {
    const hidden = field.type === 'password';
    toggle.textContent = hidden ? 'Göster' : 'Gizle';
    toggle.setAttribute('aria-label',field.labels[0].textContent + (hidden ? ' alanını göster' : ' alanını gizle'));
  };
  toggle.onclick = () => {
    field.type = field.type === 'password' ? 'text' : 'password';
    update();
  };
  update();
}
for (const confirm of document.querySelectorAll('input[name=confirm_password]')) {
  const first = confirm.form.elements.new_password || confirm.form.elements.password;
  const check = () => confirm.setCustomValidity(confirm.value && confirm.value !== first.value ? 'Şifreler eşleşmiyor.' : '');
  confirm.form.addEventListener('input',check);
  confirm.form.addEventListener('change',check);
}

// Store only a public detail ID, never form values or a redirect URL.
const authForm = document.querySelector('[data-auth]');
const resumeKey = 'brotatos.return';
if (authForm) authForm.addEventListener('submit', () => {
  try {
    sessionStorage.removeItem(resumeKey);
    const {kind,id} = authForm.dataset;
    if (['event','organizer'].includes(kind) && /^[1-9][0-9]{0,9}$/.test(id)) {
      sessionStorage.setItem(resumeKey, JSON.stringify({kind,id,expires:Date.now()+300000}));
    }
  } catch { /* Fall back to the normal Flask redirect. */ }
});
try {
  const saved = sessionStorage.getItem(resumeKey);
  if (saved) {
    sessionStorage.removeItem(resumeKey);
    const {kind,id,expires} = JSON.parse(saved);
    const base = document.body;
    if (base.hasAttribute('data-resume') && expires > Date.now() &&
        ['event','organizer'].includes(kind) && typeof id === 'string' && /^[1-9][0-9]{0,9}$/.test(id)) {
      location.replace(base.dataset[kind].replace(/0$/,id));
    }
  }
} catch { /* Normal server navigation still works. */ }

// Let keyboard users close the account menu without leaving the navigation.
const accountMenu = document.querySelector('details.account');
if (accountMenu) {
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && accountMenu.open) {
      accountMenu.open = false;
      accountMenu.querySelector('summary').focus();
    }
  });
  document.addEventListener('click', event => {
    if (!accountMenu.contains(event.target)) accountMenu.open = false;
  });
}

// A second click on a submit button must not send the form again (two orders).
document.addEventListener('submit', e => {
  if (e.defaultPrevented) return;
  if (e.target.dataset.sent) e.preventDefault();
  else e.target.dataset.sent = '1';
});
addEventListener('pageshow', () => {  // the back button shows the page as it was left
  for (const form of document.forms) delete form.dataset.sent;
});
