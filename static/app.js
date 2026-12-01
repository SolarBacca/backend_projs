"use strict";

/* Ошибка API: код статуса, detail и список ошибок валидации из тела ответа. */
class ApiError extends Error {
  constructor(status, detail, errors) {
    super(detail || ("Ошибка " + status));
    this.status = status;
    this.errors = errors || null;
  }
}

/* База URL API: пустая строка = same origin. */
const API_BASE = "";

/* Единая точка всех запросов к API.
   После входа токен подставляется в заголовок автоматически. */
const API = {
  token: null,

  async request(method, path, body) {
    const headers = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (API.token) headers["Authorization"] = "Bearer " + API.token;

    const res = await fetch(API_BASE + path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    if (!res.ok) {
      let data = null;
      try { data = await res.json(); } catch (e) { /* тело может быть пустым */ }
      throw new ApiError(res.status, data && data.detail, data && data.errors);
    }
    if (res.status === 204) return null;
    return res.json();
  },

  get(path)         { return API.request("GET", path); },
  post(path, body)  { return API.request("POST", path, body); },
  patch(path, body) { return API.request("PATCH", path, body); },
  del(path)         { return API.request("DELETE", path); },
};

/* Человекочитаемые тексты ошибок по кодам статуса. */
const ERROR_TEXT = {
  400: "Ошибка в данных формы. Проверьте поля.",
  401: "Вы не вошли в систему. Войдите и повторите действие.",
  403: "Недостаточно прав: запись принадлежит другому пользователю.",
  404: "Не найдено: возможно, запись уже удалили.",
  409: "Конфликт: дубликат или исчерпан лимит.",
  429: "Слишком много попыток. Подождите минуту.",
};

/* Вывод ошибки в общий блок. override — контекстное сообщение. */
function showError(err, override) {
  const box = document.getElementById("errors");
  const p = document.createElement("p");
  p.className = "error";

  // Ошибка сети: сервер не ответил вообще.
  if (!(err instanceof ApiError)) {
    p.textContent = "Не удалось связаться с сервером. Проверьте, что он запущен, и обновите страницу.";
    box.append(p);
    return;
  }

  p.textContent = override || ERROR_TEXT[err.status] || ("Ошибка " + err.status);

  if (override) {
    box.append(p);
    return;
  }

  // При 400 перечисляем поля, не прошедшие валидацию.
  if (err.status === 400 && Array.isArray(err.errors) && err.errors.length) {
    const fields = [...new Set(
      err.errors
        .map((e) => (Array.isArray(e.loc) ? e.loc[e.loc.length - 1] : ""))
        .filter(Boolean)
    )];
    if (fields.length) {
      p.textContent += " Проблемные поля: " + fields.join(", ") + ".";
    }
  } else if (err.message && err.message !== p.textContent) {
    p.textContent += " (" + err.message + ")";
  }

  box.append(p);
}

function clearErrors() {
  document.getElementById("errors").textContent = "";
}

/* Рендер списка мероприятий.
   Все данные выводятся через textContent/createElement (без innerHTML),
   поэтому любые строки отображаются как текст. */
function renderEvents(events) {
  const list = document.getElementById("events");
  list.textContent = "";
  for (const ev of events) {
    const li = document.createElement("li");
    li.dataset.id = ev.id;

    const title = document.createElement("strong");
    title.textContent = ev.title;

    const when = new Date(ev.date);
    const meta = document.createElement("span");
    meta.textContent =
      " — " + when.toLocaleString("ru-RU", {
        day: "2-digit", month: "2-digit", year: "numeric",
        hour: "2-digit", minute: "2-digit",
      }) +
      ", " + ev.location + ", мест: " + ev.capacity;

    const open = document.createElement("button");
    open.type = "button";
    open.textContent = "Открыть";
    open.addEventListener("click", () => openEventView(ev.id));

    const edit = document.createElement("button");
    edit.type = "button";
    edit.textContent = "Редактировать";
    edit.dataset.requiresAuth = true;
    edit.disabled = !API.token;
    edit.addEventListener("click", () => openEdit(ev.id));

    const del = document.createElement("button");
    del.type = "button";
    del.textContent = "Удалить";
    del.dataset.requiresAuth = true;
    del.disabled = !API.token;
    del.addEventListener("click", () => deleteEvent(ev.id));

    li.append(title, meta, open, edit, del);
    list.append(li);
  }
}

/* Состояние авторизации: блокировка кнопок изменений и видимость формы входа. */
function setAuthed(isAuthed, username) {
  document.querySelectorAll("[data-requires-auth]").forEach((el) => {
    el.disabled = !isAuthed;
  });
  document.getElementById("login-form").hidden = isAuthed;
  document.getElementById("logged-as").hidden = !isAuthed;
  if (isAuthed) {
    document.getElementById("logged-username").textContent = username || "";
  }
}

async function loadEvents() {
  clearErrors();
  try {
    renderEvents(await API.get("/api/events"));
  } catch (err) {
    showError(err);
  }
}

/* Сессия: токен хранится в localStorage и проверяется при загрузке страницы. */
const TOKEN_KEY = "token";

async function login(username, password) {
  const data = await API.post("/auth/login", { username, password });
  API.token = data.access_token;
  localStorage.setItem(TOKEN_KEY, API.token);
}

function logout() {
  API.token = null;
  localStorage.removeItem(TOKEN_KEY);
}

async function restoreSession() {
  API.token = localStorage.getItem(TOKEN_KEY);
  if (!API.token) {
    setAuthed(false);
    return;
  }
  try {
    const me = await API.get("/auth/me");
    setAuthed(true, me.username);
  } catch (err) {
    logout();
    setAuthed(false);
  }
}

async function deleteEvent(id) {
  clearErrors();
  try {
    await API.del("/api/events/" + id);
    await loadEvents();
  } catch (err) {
    showError(err);
  }
}

/* Демонстрация XSS-безопасности: пейлоад сохраняется как обычные данные
   и отображается текстом, поскольку рендер не использует innerHTML. */
const XSS_PAYLOAD =
  '<img src=x onerror=alert("XSS!")> ' +
  '<script>alert("XSS")<\/script> ' +
  '" onmouseover="alert(3)"';

/* Редактирование: форма предзаполняется текущими значениями, сохранение через PUT. */
let editingId = null;

/* ISO-строка из API → значение для input[type=datetime-local] (локальное время). */
function toDatetimeLocal(iso) {
  const d = new Date(iso);
  const pad = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) +
         "T" + pad(d.getHours()) + ":" + pad(d.getMinutes());
}

async function openEdit(id) {
  clearErrors();
  try {
    const ev = await API.get("/api/events/" + id);
    editingId = id;
    document.getElementById("edit-title").value = ev.title;
    document.getElementById("edit-date").value = toDatetimeLocal(ev.date);
    document.getElementById("edit-location").value = ev.location;
    document.getElementById("edit-capacity").value = ev.capacity;
    const zone = document.getElementById("edit-zone");
    zone.hidden = false;
    zone.scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (err) {
    showError(err);
  }
}

function closeEdit() {
  editingId = null;
  document.getElementById("edit-zone").hidden = true;
}

/* Страница записи: детали мероприятия и связанные регистрации. */
let currentEventId = null;

function renderEventDetails(ev) {
  document.getElementById("ev-title").textContent = ev.title;
  document.getElementById("ev-meta").textContent =
    new Date(ev.date).toLocaleString("ru-RU", {
      day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit",
    }) + " · " + ev.location + " · мест: " + ev.capacity;
}

function renderRegistrations(regs, ev) {
  document.getElementById("reg-count").textContent = regs.length + " из " + ev.capacity;
  const list = document.getElementById("reg-list");
  list.textContent = "";
  if (regs.length === 0) {
    const li = document.createElement("li");
    li.textContent = "Пока никто не зарегистрирован.";
    list.append(li);
    return;
  }
  for (const r of regs) {
    const li = document.createElement("li");
    const name = document.createElement("strong");
    name.textContent = r.name;
    const email = document.createElement("span");
    email.textContent = " — " + r.email;
    li.append(name, email);
    list.append(li);
  }
}

async function refreshEventView() {
  const ev = await API.get("/api/events/" + currentEventId);
  renderEventDetails(ev);
  renderRegistrations(
    await API.get("/api/events/" + currentEventId + "/registrations"),
    ev
  );
}

async function openEventView(id) {
  clearErrors();
  currentEventId = id;
  try {
    await refreshEventView();
    document.getElementById("create-zone").hidden = true;
    document.getElementById("list-section").hidden = true;
    document.getElementById("event-view").hidden = false;
    location.hash = "#/event/" + id;
  } catch (err) {
    showError(err);
  }
}

function closeEventView() {
  currentEventId = null;
  document.getElementById("event-view").hidden = true;
  document.getElementById("create-zone").hidden = false;
  document.getElementById("list-section").hidden = false;
  location.hash = "";
}

/* Подписка на SSE: список обновляется при изменениях на сервере. */
function subscribeRealtime() {
  const es = new EventSource("/api/events/stream");
  es.onmessage = () => loadEvents();
}

/* Обработчики интерфейса. */
document.getElementById("refresh").addEventListener("click", loadEvents);

document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearErrors();
  const username = document.getElementById("login-username").value.trim();
  const password = document.getElementById("login-password").value;
  try {
    await login(username, password);
    e.target.reset();
    setAuthed(true, username);
  } catch (err) {
    if (err.status === 401) {
      showError(err, "Неверный логин или пароль. Попробуйте ещё раз.");
    } else {
      showError(err);
    }
  }
});

document.getElementById("logout").addEventListener("click", () => {
  logout();
  setAuthed(false);
});

document.getElementById("create-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearErrors();
  const body = {
    title:    document.getElementById("create-title").value.trim(),
    date:     document.getElementById("create-date").value,
    location: document.getElementById("create-location").value.trim(),
    capacity: Number(document.getElementById("create-capacity").value),
  };
  try {
    await API.post("/api/events", body);
    e.target.reset();
    document.getElementById("create-capacity").value = 10;
    await loadEvents();
  } catch (err) {
    showError(err);
  }
});

document.getElementById("xss-demo").addEventListener("click", async () => {
  clearErrors();
  try {
    await API.post("/api/events", {
      title: XSS_PAYLOAD,
      date: new Date(Date.now() + 24 * 3600 * 1000).toISOString(),
      location: 'Тест XSS <b>жирный</b> "кавычки"',
      capacity: 1,
    });
    await loadEvents();
  } catch (err) {
    showError(err);
  }
});

document.getElementById("edit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearErrors();
  if (editingId === null) return;
  const body = {
    title:    document.getElementById("edit-title").value.trim(),
    date:     new Date(document.getElementById("edit-date").value).toISOString(),
    location: document.getElementById("edit-location").value.trim(),
    capacity: Number(document.getElementById("edit-capacity").value),
  };
  try {
    await API.request("PUT", "/api/events/" + editingId, body);
    closeEdit();
    await loadEvents();
  } catch (err) {
    showError(err);
  }
});

document.getElementById("edit-cancel").addEventListener("click", closeEdit);

document.getElementById("back-to-list").addEventListener("click", closeEventView);

document.getElementById("reg-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearErrors();
  if (currentEventId === null) return;
  const body = {
    name:  document.getElementById("reg-name").value.trim(),
    email: document.getElementById("reg-email").value.trim(),
  };
  try {
    await API.post("/api/events/" + currentEventId + "/registrations", body);
    e.target.reset();
    await refreshEventView();
  } catch (err) {
    showError(err);
  }
});

/* Инициализация: сессия, затем список или страница записи по hash-ссылке. */
const deepLink = location.hash.match(/^#\/event\/(\d+)$/);
restoreSession().then(() => {
  if (deepLink) openEventView(Number(deepLink[1]));
  else loadEvents();
});
subscribeRealtime();