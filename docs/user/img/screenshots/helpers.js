const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function until(check, timeout = 10000) {
  for (let waited = 0; waited < timeout; waited += 100) {
    const value = check();
    if (value) return value;
    await sleep(100);
  }
  throw new Error(`Timed out waiting for ${check}`);
}

function replaceText(pairs, regex = false) {
  const swap = (s) =>
    pairs.reduce((acc, [a, b]) => (regex ? acc.replace(new RegExp(a, "gm"), b) : acc.replaceAll(a, b)), s);
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) walker.currentNode.nodeValue = swap(walker.currentNode.nodeValue);
  for (const el of document.querySelectorAll("input, textarea")) el.value = swap(el.value);
}

// Show the project borrowed from the database as "docs"
replaceText([["test-builds", "docs"]]);

function recentTimes(when = "2 minutes ago") {
  replaceText([[String.raw`\b(a|an|\d+)\s+(year|month|week|day|hour)s?(,\s*\d+\s+\w+)?\s+ago\b`, when]], true);
}

function setCounters(versions, builds) {
  for (const item of document.querySelectorAll("a.item")) {
    const label = item.querySelector(".label");
    if (!label) continue;
    if (item.textContent.trim().startsWith("Versions")) label.textContent = versions;
    if (item.textContent.trim().startsWith("Builds")) label.textContent = builds;
  }
}

// Exact rename only, so "docs" inside other words is kept
function renameExact(names, to) {
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    if (names.includes(node.nodeValue.trim())) node.nodeValue = node.nodeValue.replace(node.nodeValue.trim(), to);
  }
}

// Set a form field the way typing would, so Knockout sees it
function setValue(selector, value) {
  const el = document.querySelector(selector);
  el.value = value;
  for (const type of ["input", "change", "blur"]) el.dispatchEvent(new Event(type, { bubbles: true }));
}

// The element with a text node of exactly this text, like Playwright's text="..."
function byText(text, root = document.body) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    if (walker.currentNode.nodeValue.trim() === text) return walker.currentNode.parentElement;
  }
}

function removePagination() {
  document.querySelectorAll(".ui.pagination.menu").forEach((el) => el.remove());
}

function xpath(expression) {
  return document.evaluate(expression, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
}

// 31 days of plausible numbers: weekday highs, weekend dips, some noise
function dailySeries(average, seed) {
  let state = seed;
  const random = () => {
    state = (state * 1664525 + 1013904223) % 4294967296;
    return state / 4294967296;
  };
  return Array.from({ length: 31 }, (_, day) => {
    const weekend = [5, 6].includes(day % 7);
    const trend = 1 + 0.15 * Math.sin((day / 31) * Math.PI);
    return Math.round(average * trend * (0.85 + 0.3 * random()) * (weekend ? 0.45 : 1));
  });
}

async function chartData(values) {
  const chart = await until(() => window.Chart && Object.values(Chart.instances)[0]);
  chart.data.datasets[0].data = values;
  chart.update(0);
}

function fillQueries(queries) {
  removePagination();
  document.querySelectorAll("table tbody tr").forEach((row, i) => {
    if (i >= queries.length) return row.remove();
    const [term, results, searches] = queries[i];
    row.querySelector(".header .content").textContent = term;
    const items = row.querySelectorAll(".horizontal.list .item");
    items[0].textContent = `${results} results`;
    items[1].textContent = `${searches} queries`;
  });
}

function fillPages(pages) {
  removePagination();
  const tbody = document.querySelector("table tbody");
  const template = tbody.querySelector("tr");
  const original = template.querySelector("a").textContent.trim();
  tbody.replaceChildren();
  for (const [path, views] of pages) {
    const row = template.cloneNode(true);
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.nodeValue.trim() === original) node.nodeValue = path;
      if (/^\d[\d,]* views?$/.test(node.nodeValue.trim())) node.nodeValue = `${views} views`;
    }
    tbody.append(row);
  }
}

// Search fields get sample results instead of calling the API
function fakeSearch(search, results) {
  jQuery(search).search("setting", "apiSettings", {
    mockResponse: { count: results.length, next: null, previous: null, results },
  });
}

