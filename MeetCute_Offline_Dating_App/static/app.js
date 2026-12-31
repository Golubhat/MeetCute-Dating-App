const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
let sessionToken = sessionStorage.getItem("meetcute_session") || "";
let currentUser = null;
let currentPreferences = null;
let selectedConversation = null;
let selectedConversationReadOnly = false;
let loadingMessageMatches = false;

const THEME_KEY = "meetcute_theme";
function applyTheme(theme) {
  const chosen = theme === "dark" ? "dark" : "light";
  document.body.dataset.theme = chosen;
  const button = $("#themeToggle");
  if (button) {
    button.textContent = chosen === "dark" ? "☀️ Light mode" : "🌙 Dark mode";
    button.setAttribute("aria-pressed", String(chosen === "dark"));
    button.setAttribute("aria-label", chosen === "dark" ? "Switch to light mode" : "Switch to dark mode");
  }
  const meta = $("#themeColorMeta");
  if (meta) meta.content = chosen === "dark" ? "#17141b" : "#fbf3f6";
}
function initTheme() {
  let saved = "light";
  try { saved = localStorage.getItem(THEME_KEY) || "light"; } catch (_) {}
  applyTheme(saved);
  $("#themeToggle")?.addEventListener("click", () => {
    const next = document.body.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
    try { localStorage.setItem(THEME_KEY, next); } catch (_) {}
  });
}
initTheme();
function formatCooldown(hours) {
  const totalSeconds = Math.max(0, Math.round(Number(hours || 0) * 3600));
  if (totalSeconds === 0) return "0s";
  if (totalSeconds % 3600 === 0) return `${totalSeconds / 3600}h`;
  if (totalSeconds % 60 === 0) {
    const totalMinutes = totalSeconds / 60;
    const h = Math.floor(totalMinutes / 60), m = totalMinutes % 60;
    return h ? `${h}h ${m}m` : `${m}m`;
  }
  const h = Math.floor(totalSeconds / 3600), m = Math.floor((totalSeconds % 3600) / 60), sec = totalSeconds % 60;
  return [h ? `${h}h` : "", m ? `${m}m` : "", sec ? `${sec}s` : ""].filter(Boolean).join(" ");
}

function fileAsDataUrl(file) {
  if (!file) return Promise.resolve("");
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) return Promise.reject(new Error("Choose a JPEG, PNG or WebP image."));
  if (file.size > 2 * 1024 * 1024) return Promise.reject(new Error("Display picture must be 2 MB or smaller."));
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("The selected image could not be read."));
    reader.readAsDataURL(file);
  });
}
function clampPosition(value) { return Math.max(0, Math.min(100, Number(value ?? 50) || 0)); }
function setPhotoPosition(img, x, y) {
  if (img) img.style.objectPosition = `${clampPosition(x)}% ${clampPosition(y)}%`;
}
function bindCropControls({xId, yId, xValueId, yValueId, img, controlsId}) {
  const x = $(xId), y = $(yId), xv = $(xValueId), yv = $(yValueId), controls = controlsId ? $(controlsId) : null;
  const update = () => {
    if (xv) xv.textContent = `${x.value}%`;
    if (yv) yv.textContent = `${y.value}%`;
    setPhotoPosition(img, x.value, y.value);
  };
  x?.addEventListener("input", update); y?.addEventListener("input", update); update();
  return { update, show: value => { if (controls) controls.hidden = !value; } };
}
function showImagePreview(fileInput, img, wrap) {
  fileInput?.addEventListener("change", async () => {
    const file = fileInput.files?.[0];
    if (!file) { if (wrap) wrap.hidden = true; return; }
    if (fileInput.id === "profilePhoto") $("#removeProfilePhoto").checked = false;
    try {
      const url = await fileAsDataUrl(file);
      img.src = url;
      if (fileInput.id === "regPhoto") { $("#regCropControls").hidden = false; }
      if (fileInput.id === "profilePhoto") { $("#profileCropControls").hidden = false; }
      if (wrap) wrap.hidden = false;
      else {
        img.hidden = false;
        if (fileInput.id === "profilePhoto") $("#profilePhotoPlaceholder").hidden = true;
      }
    } catch (err) {
      fileInput.value = "";
      showMessage(fileInput.id === "profilePhoto" ? $("#appMessage") : $("#authMessage"), err.message);
    }
  });
}
function api(path, method = "GET", body) {
  const headers = { "Content-Type": "application/json" };
  if (sessionToken) headers["X-Session-Token"] = sessionToken;
  return fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
    .then(async response => {
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Request failed.");
      return result;
    });
}
function showMessage(el, message, good = false) {
  el.textContent = message;
  el.style.color = good ? "#22764f" : "#b42355";
}
function formObject(form) {
  return Object.fromEntries(new FormData(form).entries());
}
function setOptions(select, start, end, includeAny = false) {
  if (!select) return;
  const old = select.value;
  select.innerHTML = "";
  if (includeAny) {
    const opt = document.createElement("option"); opt.value = ""; opt.textContent = "Any"; select.append(opt);
  }
  for (let n = start; n <= end; n++) {
    const opt = document.createElement("option"); opt.value = String(n); opt.textContent = String(n); select.append(opt);
  }
  if ([...select.options].some(o => o.value === old)) select.value = old;
}
function setupHeightInputs() {
  $$('select[name="heightFt"]').forEach(s => setOptions(s, 3, 8));
  $$('select[name="heightIn"]').forEach(s => setOptions(s, 0, 11));
  $$('select[name="heightMinFt"], select[name="heightMaxFt"]').forEach(s => setOptions(s, 3, 8, true));
  $$('select[name="heightMinIn"], select[name="heightMaxIn"]').forEach(s => setOptions(s, 0, 11, true));
  // Preference feet/inches selectors can be independently blank, meaning no bound.
  $$('select[name="heightMinFt"], select[name="heightMaxFt"], select[name="heightMinIn"], select[name="heightMaxIn"]').forEach(s => {
    const first = s.options[0];
    if (first && first.value === "Any") { first.value = ""; }
  });
}
function syncGenderOther(selectId, wrapId, form) {
  const select = $(selectId), wrap = $(wrapId);
  if (!select || !wrap) return;
  const input = $('input[name="genderOther"]', wrap);
  const update = () => { wrap.hidden = select.value !== "Other"; input.required = select.value === "Other"; };
  select.addEventListener("change", update); update();
}
function switchAuth(mode) {
  $$(".auth-tab").forEach(b => b.classList.toggle("active", b.dataset.auth === mode));
  $("#registerPane").hidden = mode !== "register";
  $("#loginPane").hidden = mode !== "login";
  $("#authMessage").textContent = "";
}
$$(".auth-tab").forEach(b => b.addEventListener("click", () => switchAuth(b.dataset.auth)));
syncGenderOther("#regGender", "#regGenderOtherWrap");
syncGenderOther("#profileGender", "#profileGenderOtherWrap");
setupHeightInputs();
showImagePreview($("#regPhoto"), $("#regPhotoPreview"), $("#regPhotoPreviewWrap"));
showImagePreview($("#profilePhoto"), $("#profilePhotoPreview"), null);
const regCrop = bindCropControls({xId:"#regPhotoX", yId:"#regPhotoY", xValueId:"#regPhotoXValue", yValueId:"#regPhotoYValue", img:$("#regPhotoPreview"), controlsId:"#regCropControls"});
const profileCrop = bindCropControls({xId:"#profilePhotoX", yId:"#profilePhotoY", xValueId:"#profilePhotoXValue", yValueId:"#profilePhotoYValue", img:$("#profilePhotoPreview"), controlsId:"#profileCropControls"});
$("#removeProfilePhoto")?.addEventListener("change", e => {
  if (e.target.checked) {
    $("#profilePhoto").value = "";
    $("#profilePhotoPreview").hidden = true;
    $("#profilePhotoPlaceholder").hidden = false;
    $("#profileCropControls").hidden = true;
  } else {
    $("#profilePhotoPreview").hidden = !currentUser?.photoUrl;
    $("#profilePhotoPlaceholder").hidden = !!currentUser?.photoUrl;
  }
});

$("#registerForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = formObject(e.currentTarget);
  if (f.password !== f.confirmPassword) {
    showMessage($("#authMessage"), "Passwords do not match.");
    $("#regConfirmPassword").focus();
    return;
  }
  let photoDataUrl = "";
  try { photoDataUrl = await fileAsDataUrl($("#regPhoto").files?.[0]); }
  catch (err) { showMessage($("#authMessage"), err.message); return; }
  const data = {
    username: f.username, password: f.password, confirmPassword: f.confirmPassword, photoDataUrl,
    photoPositionX: Number($("#regPhotoX").value), photoPositionY: Number($("#regPhotoY").value), displayName: f.displayName,
    gender: f.gender, genderOther: f.genderOther || "", age: f.age,
    country: f.country, state: f.state, city: f.city, heightFt: f.heightFt, heightIn: f.heightIn,
    religion: f.religion, aboutMe: f.aboutMe, autoSwipe: f.autoSwipe === "true",
    lookingFor: f.lookingFor, ageMin: f.ageMin, ageMax: f.ageMax,
    prefCountry: f.prefCountry, prefState: f.prefState, prefCity: f.prefCity,
    prefReligion: f.prefReligion, heightMinFt: f.heightMinFt, heightMinIn: f.heightMinIn,
    heightMaxFt: f.heightMaxFt, heightMaxIn: f.heightMaxIn
  };
  try {
    const result = await api("/api/register", "POST", data);
    sessionToken = result.token; sessionStorage.setItem("meetcute_session", sessionToken);
    await enterApp();
  } catch (err) { showMessage($("#authMessage"), err.message); }
});
$("#loginForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = formObject(e.currentTarget);
  try {
    const result = await api("/api/login", "POST", f);
    sessionToken = result.token; sessionStorage.setItem("meetcute_session", sessionToken);
    await enterApp();
  } catch (err) { showMessage($("#authMessage"), err.message); }
});
$("#logoutBtn").addEventListener("click", async () => {
  try { await api("/api/logout", "POST", {}); } catch (_) {}
  sessionToken = ""; sessionStorage.removeItem("meetcute_session");
  currentUser = null; currentPreferences = null;
  $("#appView").hidden = true; $("#authView").hidden = false; $("#topActions").hidden = true;
  switchAuth("login");
});
$("#brandHome").addEventListener("click", e => { e.preventDefault(); if (currentUser) showPane("discover"); });

function showPane(name) {
  $$(".nav-tab").forEach(b => b.classList.toggle("active", b.dataset.view === name));
  ["discover", "matches", "messages", "profile", "preferences", "account"].forEach(n => $(`#${n}Pane`).hidden = n !== name);
  $("#appMessage").textContent = "";
  if (name === "discover") loadDiscover();
  if (name === "matches") loadMatches();
  if (name === "messages") loadMessageMatches();
  if (name === "profile") fillProfileForm();
  if (name === "preferences") fillPreferencesForm();
}
$$(".nav-tab").forEach(b => b.addEventListener("click", () => showPane(b.dataset.view)));
$("#refreshDiscover").addEventListener("click", loadDiscover);
$("#refreshMatches").addEventListener("click", loadMatches);
$("#refreshMessages").addEventListener("click", loadMessageMatches);
// Keep the open conversation in sync with account deletions made in another session.
setInterval(() => {
  if (currentUser && !$("#messagesPane").hidden) loadMessageMatches();
}, 4000);
$("#closeConversation").addEventListener("click", () => {
  selectedConversation = null;
  selectedConversationReadOnly = false;
  $("#conversationPanel").hidden = true;
});

async function enterApp() {
  try {
    const data = await api("/api/me");
    currentUser = data.user; currentPreferences = data.preferences;
    $("#authView").hidden = true; $("#appView").hidden = false; $("#topActions").hidden = false;
    $("#signedInAs").textContent = `Signed in as ${currentUser.username}`;
    $("#welcomeTitle").textContent = `Hello, ${currentUser.displayName || currentUser.username}!`;
    $("#leftCooldownLabel").textContent = formatCooldown(data.settings.leftSwipeCooldownHours);
    $("#unmatchCooldownLabel").textContent = formatCooldown(data.settings.unmatchCooldownHours);
    updateMatchCount();
    showPane("discover");
  } catch (_) {
    sessionToken = ""; sessionStorage.removeItem("meetcute_session");
    $("#authView").hidden = false; $("#appView").hidden = true; $("#topActions").hidden = true;
  }
}
function fillProfileForm() {
  if (!currentUser) return;
  const f = $("#profileForm");
  const set = (name, value) => { if (f.elements[name]) f.elements[name].value = value ?? ""; };
  set("displayName", currentUser.displayName === currentUser.username ? "" : currentUser.displayName);
  set("gender", currentUser.gender); set("genderOther", currentUser.genderOther);
  set("age", currentUser.age); set("country", currentUser.country); set("state", currentUser.state);
  set("city", currentUser.city); set("heightFt", currentUser.heightFt); set("heightIn", currentUser.heightIn);
  set("religion", currentUser.religion); set("aboutMe", currentUser.aboutMe);
  set("autoSwipe", String(currentUser.autoSwipe));
  $("#profileUsername").value = currentUser.username;
  $("#profilePhoto").value = "";
  $("#removeProfilePhoto").checked = false;
  $("#profilePhotoPreview").src = currentUser.photoUrl || "";
  $("#profilePhotoPreview").hidden = !currentUser.photoUrl;
  $("#profilePhotoPlaceholder").hidden = !!currentUser.photoUrl;
  $("#profileCropControls").hidden = !currentUser.photoUrl;
  $("#profilePhotoX").value = currentUser.photoPositionX ?? 50;
  $("#profilePhotoY").value = currentUser.photoPositionY ?? 50;
  setPhotoPosition($("#profilePhotoPreview"), $("#profilePhotoX").value, $("#profilePhotoY").value);
  $("#profilePhotoXValue").textContent = `${$("#profilePhotoX").value}%`;
  $("#profilePhotoYValue").textContent = `${$("#profilePhotoY").value}%`;
  $("#profileGender").dispatchEvent(new Event("change"));
}
function fillPreferencesForm() {
  if (!currentPreferences) return;
  const f = $("#preferencesForm"), p = currentPreferences;
  const set = (name, value) => { if (f.elements[name]) f.elements[name].value = value ?? ""; };
  set("lookingFor", p.looking_for); set("ageMin", p.age_min); set("ageMax", p.age_max);
  set("prefCountry", p.country); set("prefState", p.state); set("prefCity", p.city); set("prefReligion", p.religion);
  const min = p.height_min_total_inches ? Number(p.height_min_total_inches) : null;
  const max = p.height_max_total_inches ? Number(p.height_max_total_inches) : null;
  set("heightMinFt", min === null ? "" : Math.floor(min / 12));
  set("heightMinIn", min === null ? "" : min % 12);
  set("heightMaxFt", max === null ? "" : Math.floor(max / 12));
  set("heightMaxIn", max === null ? "" : max % 12);
}
$("#profileForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = formObject(e.currentTarget);
  let photoDataUrl = "";
  try { photoDataUrl = await fileAsDataUrl($("#profilePhoto").files?.[0]); }
  catch (err) { showMessage($("#appMessage"), err.message); return; }
  const data = { ...f, age: f.age, heightFt: f.heightFt, heightIn: f.heightIn, autoSwipe: f.autoSwipe === "true",
    photoDataUrl, photoPositionX: Number($("#profilePhotoX").value), photoPositionY: Number($("#profilePhotoY").value),
    removePhoto: $("#removeProfilePhoto").checked };
  try {
    const result = await api("/api/profile", "POST", data);
    currentUser = result.user;
    $("#welcomeTitle").textContent = `Hello, ${currentUser.displayName}!`;
    $("#profilePhoto").value = "";
    $("#profilePhotoPreview").src = currentUser.photoUrl || "";
    $("#profilePhotoPreview").hidden = !currentUser.photoUrl;
    $("#profilePhotoPlaceholder").hidden = !!currentUser.photoUrl;
    $("#profileCropControls").hidden = !currentUser.photoUrl;
    $("#profilePhotoX").value = currentUser.photoPositionX ?? 50;
    $("#profilePhotoY").value = currentUser.photoPositionY ?? 50;
    setPhotoPosition($("#profilePhotoPreview"), $("#profilePhotoX").value, $("#profilePhotoY").value);
    $("#profilePhotoXValue").textContent = `${$("#profilePhotoX").value}%`;
    $("#profilePhotoYValue").textContent = `${$("#profilePhotoY").value}%`;
    $("#removeProfilePhoto").checked = false;
    showMessage($("#appMessage"), "Profile saved.", true);
  } catch (err) { showMessage($("#appMessage"), err.message); }
});
$("#preferencesForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = formObject(e.currentTarget);
  const data = { ...f, ageMin: f.ageMin, ageMax: f.ageMax };
  try {
    await api("/api/preferences", "POST", data);
    currentPreferences = (await api("/api/me")).preferences;
    showMessage($("#appMessage"), "Preferences saved.", true);
  } catch (err) { showMessage($("#appMessage"), err.message); }
});

$("#deleteAccountForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = formObject(e.currentTarget);
  if (!f.confirmDelete) {
    showMessage($("#appMessage"), "Please confirm that you understand the deletion.");
    return;
  }
  if (!confirm("Permanently delete this account and all associated local data? This cannot be undone.")) return;
  try {
    await api("/api/delete-account", "POST", {
      confirmUsername: f.confirmUsername,
      password: f.password
    });
    sessionToken = ""; sessionStorage.removeItem("meetcute_session");
    currentUser = null; currentPreferences = null; selectedConversation = null; selectedConversationReadOnly = false;
    $("#appView").hidden = true; $("#authView").hidden = false; $("#topActions").hidden = true;
    $("#deleteAccountForm").reset();
    switchAuth("register");
    showMessage($("#authMessage"), "Account and associated data deleted.", true);
  } catch (err) {
    showMessage($("#appMessage"), err.message);
  }
});

function avatarFor(profile) {
  const icons = { Man: "☻", Woman: "♡", Other: "✿" };
  return icons[profile.gender] || "♡";
}
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
}
function profileCard(p, matched = false) {
  const card = document.createElement("article");
  card.className = `profile-card${matched ? " match-card" : ""}`;
  const height = `${p.heightFt}′ ${p.heightIn}″`;
  card.innerHTML = `
    <div class="profile-avatar">${p.photoUrl ? `<img src="${escapeHtml(p.photoUrl)}" style="object-position:${clampPosition(p.photoPositionX)}% ${clampPosition(p.photoPositionY)}%" alt="${escapeHtml(p.displayName)}'s display picture" loading="lazy">` : avatarFor(p)}</div>
    <div class="profile-body">
      <div class="profile-title"><h3>${escapeHtml(p.displayName)}</h3><span>${p.age}</span></div>
      <div class="profile-location">${escapeHtml([p.city, p.state, p.country].filter(Boolean).join(", "))}</div>
      <div class="profile-meta">
        <span class="tag">${escapeHtml(p.gender === "Other" ? (p.genderOther || "Other") : p.gender)}</span>
        <span class="tag">${height}</span>
        ${p.religion ? `<span class="tag">${escapeHtml(p.religion)}</span>` : ""}
        ${p.autoSwipe ? '<span class="tag">Auto-Swipe on</span>' : ""}
      </div>
      <p class="profile-bio">${escapeHtml(p.aboutMe || "This person hasn't added a bio yet.")}</p>
      <div class="card-actions">
        ${matched ? `<button class="btn btn-like" data-action="message">✉ Message</button><button class="btn btn-pass" data-action="unmatch">Unmatch</button>` :
          `<button class="btn btn-pass" data-action="left">✕ Pass</button><button class="btn btn-like" data-action="right">♥ Like</button>`}
      </div>
    </div>`;
  if (matched) {
    $('[data-action="message"]', card).addEventListener("click", async () => {
      // showPane("messages") already starts loading the conversation list.
      // Do not call loadMessageMatches() again here: concurrent list loads can
      // append duplicate rows when opened from the Matches tab.
      showPane("messages");
      await openConversation(p.username, p.displayName);
    });
    $('[data-action="unmatch"]', card).addEventListener("click", async () => {
      if (!confirm(`Unmatch with ${p.displayName}? You won't see each other for the configured cooldown.`)) return;
      try {
        await api("/api/unmatch", "POST", { target: p.username });
        showMessage($("#appMessage"), "Match ended. The unmatch cooldown has started.", true);
        await loadMatches(); await updateMatchCount();
      } catch (err) { showMessage($("#appMessage"), err.message); }
    });
  } else {
    $$("[data-action]", card).forEach(btn => btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        const result = await api("/api/swipe", "POST", { target: p.username, direction: btn.dataset.action });
        if (result.matched) showMessage($("#appMessage"), `It's a match with ${p.displayName}!`, true);
        await loadDiscover(); await updateMatchCount();
      } catch (err) { showMessage($("#appMessage"), err.message); btn.disabled = false; }
    }));
  }
  return card;
}
async function loadMessageMatches() {
  if (!currentUser || loadingMessageMatches) return;
  loadingMessageMatches = true;
  try { await refreshMessageMatches(); }
  finally { loadingMessageMatches = false; }
}

async function refreshMessageMatches() {
  if (!currentUser) return;
  const root = $("#messageMatchList");
  root.innerHTML = "";
  try {
    const [data, unmatchedData] = await Promise.all([
      api("/api/matches"), api("/api/unmatched-chats")
    ]);
    const visibleActive = data.matches || [];
    const archived = unmatchedData.conversations || [];
    $("#messageEmpty").hidden = visibleActive.length + archived.length !== 0;

    visibleActive.forEach(m => {
      const p = m.profile;
      const row = document.createElement("div");
      row.className = "message-match-row";
      const avatar = document.createElement("div");
      avatar.className = "message-avatar";
      if (p.photoUrl) {
        const img = document.createElement("img");
        img.src = p.photoUrl; img.alt = ""; img.loading = "lazy"; setPhotoPosition(img, p.photoPositionX, p.photoPositionY); avatar.append(img);
      } else avatar.textContent = avatarFor(p);
      const details = document.createElement("div");
      details.className = "message-match-details";
      const title = document.createElement("strong");
      title.textContent = p.displayName;
      const sub = document.createElement("span");
      sub.textContent = [p.city, p.country].filter(Boolean).join(", ");
      details.append(title, sub);
      const btn = document.createElement("button");
      btn.className = "btn btn-quiet btn-small";
      btn.textContent = selectedConversation === p.username ? "Open conversation" : "Message";
      btn.addEventListener("click", () => openConversation(p.username, p.displayName, false));
      row.append(avatar, details, btn);
      root.append(row);
    });

    archived.forEach(c => {
      const row = document.createElement("div");
      row.className = "message-match-row archived-conversation";
      const avatar = document.createElement("div");
      avatar.className = "message-avatar";
      if (c.photoUrl) {
        const img = document.createElement("img"); img.src = c.photoUrl; img.alt = ""; img.loading = "lazy"; setPhotoPosition(img, c.photoPositionX, c.photoPositionY); avatar.append(img);
      } else avatar.textContent = "♡";
      const details = document.createElement("div");
      details.className = "message-match-details";
      const title = document.createElement("strong");
      title.textContent = c.displayName || c.username;
      const sub = document.createElement("span");
      sub.textContent = c.unmatchedBy === currentUser.username
        ? "You unmatched · read-only until you match again"
        : `${c.unmatchedBy || c.displayName} unmatched you · read-only until you match again`;
      details.append(title, sub);
      const btn = document.createElement("button");
      btn.className = "btn btn-quiet btn-small";
      btn.textContent = selectedConversation === c.username ? "Open conversation" : "View conversation";
      btn.addEventListener("click", () => openConversation(c.username, c.displayName, true));
      row.append(avatar, details, btn);
      root.append(row);
    });

    if (selectedConversation && visibleActive.some(m => m.profile.username === selectedConversation)) {
      selectedConversationReadOnly = false;
      $("#conversationPanel").hidden = false;
      $("#conversationTitle").textContent = "Conversation";
      $("#conversationSubtitle").textContent = "Active match";
      $("#messageForm").hidden = false;
      await loadConversationMessages();
    } else if (selectedConversation && archived.some(c => c.username === selectedConversation)) {
      selectedConversationReadOnly = true;
      const archivedMatch = archived.find(c => c.username === selectedConversation);
      $("#conversationPanel").hidden = false;
      $("#conversationTitle").textContent = "Conversation";
      $("#conversationSubtitle").textContent = archivedMatch.unmatchedBy === currentUser.username
        ? "You unmatched · read-only until you match again"
        : `${archivedMatch.unmatchedBy || archivedMatch.displayName} unmatched you · read-only until you match again`;
      $("#messageForm").hidden = true;
      await loadConversationMessages();
    } else if (selectedConversation) {
      selectedConversation = null;
      selectedConversationReadOnly = false;
      $("#conversationPanel").hidden = true;
      $("#messageForm").hidden = false;
    }
  } catch (err) { showMessage($("#appMessage"), err.message); }
}

async function openConversation(username, displayName, readOnly = false) {
  selectedConversation = username;
  selectedConversationReadOnly = readOnly;
  $("#conversationPanel").hidden = false;
  $("#conversationTitle").textContent = "Conversation";
  const row = readOnly ? [...document.querySelectorAll(".archived-conversation")].find(el => el.querySelector("strong")?.textContent === displayName) : null;
  const subtitle = row?.querySelector("span")?.textContent;
  $("#conversationSubtitle").textContent = readOnly ? (subtitle || "Unmatched · read-only until you match again") : "Active match · messages are stored locally";
  $("#messageForm").hidden = readOnly;
  await loadConversationMessages();
  if (!readOnly) $("#messageText").focus();
}

async function loadConversationMessages() {
  if (!selectedConversation) return;
  const root = $("#conversationMessages");
  try {
    const data = await api(`/api/messages?with=${encodeURIComponent(selectedConversation)}`);
    root.innerHTML = "";
    if (!data.messages.length) {
      const empty = document.createElement("p");
      empty.className = "conversation-empty";
      empty.textContent = "No messages yet. Say hello!";
      root.append(empty);
    }
    data.messages.forEach(message => {
      const bubble = document.createElement("div");
      bubble.className = `message-bubble${message.system ? " system-notice" : (message.from === currentUser.username ? " mine" : "")}`;
      const text = document.createElement("p");
      text.textContent = message.text;
      const time = document.createElement("time");
      time.dateTime = new Date(message.createdAt * 1000).toISOString();
      time.textContent = new Date(message.createdAt * 1000).toLocaleString();
      bubble.append(text, time);
      root.append(bubble);
    });
    root.scrollTop = root.scrollHeight;
  } catch (err) {
    showMessage($("#appMessage"), err.message);
    $("#conversationPanel").hidden = true;
  }
}

$("#messageForm").addEventListener("submit", async e => {
  e.preventDefault();
  const input = $("#messageText");
  const text = input.value.trim();
  if (!text || !selectedConversation || selectedConversationReadOnly) return;
  const send = $('button[type="submit"]', e.currentTarget);
  send.disabled = true;
  try {
    await api("/api/messages", "POST", { target: selectedConversation, text });
    input.value = "";
    await loadConversationMessages();
  } catch (err) { showMessage($("#appMessage"), err.message); }
  finally { send.disabled = false; }
});

async function loadDiscover() {
  if (!currentUser) return;
  const root = $("#discoverCards"); root.innerHTML = "";
  try {
    const data = await api("/api/discover");
    data.profiles.forEach(p => root.append(profileCard(p)));
    $("#discoverEmpty").hidden = data.profiles.length !== 0;
  } catch (err) { showMessage($("#appMessage"), err.message); }
}
async function loadMatches() {
  if (!currentUser) return;
  const root = $("#matchCards"); root.innerHTML = "";
  try {
    const data = await api("/api/matches");
    data.matches.forEach(m => root.append(profileCard(m.profile, true)));
    $("#matchesEmpty").hidden = data.matches.length !== 0;
    $("#matchCount").textContent = data.matches.length;
  } catch (err) { showMessage($("#appMessage"), err.message); }
}
async function updateMatchCount() {
  try { const d = await api("/api/matches"); $("#matchCount").textContent = d.matches.length; } catch (_) {}
}
enterApp();
