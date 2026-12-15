(() => {
  'use strict';
  const byId = (id) => document.getElementById(id);
  const form = byId('settingsForm');
  const save = byId('saveSettings');
  const discard = byId('discard');
  const editor = byId('editor');
  const status = byId('settingsStatus');
  const sections = [
    [
      'Internet',
      'Separate IPv4 addresses with commas. Public TCP and DNS hosts must also appear in Internet targets.',
      [
        ['PUBLIC_TARGETS', 'Internet targets', 'Up to 6 IPs'],
        ['TCP_TARGETS', 'TCP connections', '1.1.1.1:443, 8.8.8.8:443'],
        ['DNS_RESOLVERS', 'Public DNS', '1.1.1.1'],
        ['DNS_QUERY', 'DNS query name', 'example.org'],
      ],
    ],
    [
      'Network paths',
      'Only use an ISP hop you recognize. If you are unsure, leave it empty.',
      [
        ['LAN_TARGETS', 'Gateway', 'Router IP'],
        ['EDGE_TARGETS', 'ISP edge', 'Optional'],
      ],
    ],
    [
      'Private monitoring',
      'These checks appear in Live without triggering internet outages. Add a resolver to a device group too if you also want to ping it.',
      [
        ['PRIVATE_DNS', 'Independent DNS', 'Pi-hole or AdGuard Home IP'],
        ['LOCAL_TARGETS', 'LAN devices', 'Local IPv4 addresses'],
        ['TAILSCALE_TARGETS', 'VPN or Tailscale', 'Reachable peer addresses'],
      ],
    ],
  ];
  const fields = new Map();
  let snapshot, names, timer;
  function element(tag, text) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
  }
  function field(parent, title, placeholder) {
    const label = element('label');
    const input = element('input');
    input.type = 'text';
    input.spellcheck = false;
    input.placeholder = placeholder;
    label.append(element('span', title), input);
    parent.append(label);
    return input;
  }
  for (const [title, hint, rows] of sections) {
    const section = element('section');
    section.className = 'panel';
    section.append(element('h2', title), element('p', hint));
    for (const [key, label, placeholder] of rows) {
      const input = field(section, label, placeholder);
      input.name = key;
      input.maxLength = key === 'DNS_QUERY' ? 253 : 512;
      fields.set(key, input);
      input.addEventListener('input', renderNames);
    }
    byId('targetGroups').append(section);
  }
  function addresses() {
    const result = new Set();
    for (const [key, input] of fields) {
      if (key === 'DNS_QUERY') continue;
      for (const entry of input.value.split(',')) {
        const ip = entry.trim().split(':')[0];
        if (/^(?:\d{1,3}\.){3}\d{1,3}$/.test(ip)) result.add(ip);
      }
    }
    return result;
  }
  function renderNames() {
    const group = byId('deviceNames');
    group.replaceChildren();
    for (const ip of addresses()) {
      const input = field(group, ip, 'Optional name');
      input.value = names[ip] || '';
      input.maxLength = 48;
      input.addEventListener('input', () => {
        names[ip] = input.value;
      });
    }
  }
  function display(text, problem = false) {
    status.textContent = text;
    status.classList.toggle('problem', problem);
  }
  function reset() {
    for (const [key, input] of fields) input.value = snapshot.values[key].split(',').join(', ');
    names = { ...snapshot.values.names };
    renderNames();
    editor.disabled = false;
    save.disabled = discard.disabled = true;
    display(snapshot.applied ? 'Monitoring current targets' : 'Waiting for the next measurement cycle…');
    if (!snapshot.applied) timer = setTimeout(checkApplied, 5000);
  }
  async function getSettings() {
    const response = await fetch('/api/settings');
    if (!response.ok) throw new Error('Could not load settings. Reload to try again.');
    return response.json();
  }
  async function checkApplied() {
    try {
      const next = await getSettings();
      if (!save.disabled || editor.disabled) return;
      if (next.revision !== snapshot.revision) {
        display('Settings changed elsewhere. Reload to see them.', true);
        return;
      }
      if (next.applied) {
        snapshot.applied = true;
        display('Monitoring current targets');
        return;
      }
    } catch {
      display('Waiting for the dashboard to reconnect…', true);
    }
    timer = setTimeout(checkApplied, 5000);
  }
  form.addEventListener('input', () => {
    clearTimeout(timer);
    save.disabled = discard.disabled = false;
    display('Unsaved changes');
  });
  discard.addEventListener('click', reset);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (save.disabled) return;
    const values = { names: {} };
    for (const [key, input] of fields) values[key] = input.value.trim();
    for (const ip of addresses()) if (names[ip]?.trim()) values.names[ip] = names[ip].trim();
    editor.disabled = save.disabled = discard.disabled = true;
    display('Saving…');
    try {
      const response = await fetch('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', 'X-Pinglog-Revision': snapshot.revision },
        body: JSON.stringify(values),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Could not save settings.');
      snapshot = result;
      reset();
    } catch (error) {
      editor.disabled = save.disabled = discard.disabled = false;
      display(error.message || 'Check your connection and try again.', true);
    }
  });
  getSettings()
    .then((result) => {
      snapshot = result;
      reset();
    })
    .catch((error) => display(error.message, true));
})();
