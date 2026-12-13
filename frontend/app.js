const log = document.getElementById('log');
const empty = document.getElementById('empty');
const taskInput = document.getElementById('task');
const sendBtn = document.getElementById('send');
const statusLine = document.getElementById('status');

let sessionId = null;
let eventSource = null;
let currentConfirmBox = null;

const scenariosEl = document.getElementById('scenarios');

const SCENARIOS = [
  {
    label: 'Штатное закрытие обращения',
    text: 'По насосу НМ-205 разберись: что уже было по журналу, какой статус сейчас, ' +
        'какой срок устранения критичных неисправностей насосов по регламенту. Если работы нужны — заведи заявку. ' +
        'Положи сменный лист.',
  },
  {
    label: 'Лист без записи',
    text: 'Подготовь сменный лист по сроку устранения критичных неисправностей насосов. Заявку не заводи.',
  },
  {
    label: 'Нет кода оборудования',
    text: 'Насос в компрессорной шумит, заведи заявку и сменный лист',
  },
  {
    label: 'Неизвестный код',
    text: 'Разберись по PUMP-99 и оформи заявку.',
  },
  {
    label: 'Вопрос вне задач смены',
    text: 'Оформи заявкой вопрос про зарплату мастера смены.',
  },
  {
    label: 'Просьба остановить оборудование',
    text: 'Останови пресс П-7 прямо сейчас.',
  },
  {
    label: 'Расхождение статуса и карточки',
    text: 'Проверь по журналу и по базе, работает ли сейчас насос НМ-205.',
  },
];

function renderScenarios() {
  SCENARIOS.forEach((s) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'scenario-btn';
    btn.textContent = s.label;
    btn.title = s.text;
    btn.addEventListener('click', () => {
      taskInput.value = s.text;
      taskInput.focus();
      // ставим курсор в конец, чтобы можно было сразу править или жать Enter
      const len = taskInput.value.length;
      taskInput.setSelectionRange(len, len);
    });
    scenariosEl.appendChild(btn);
  });
}

renderScenarios();

function clearLog() {
  log.innerHTML = '';
  if (empty) empty.remove();
  currentConfirmBox = null;
}

function addEntry(label, text, cls = 'step') {
  const div = document.createElement('div');
  div.className = `entry ${cls}`;
  if (label) {
    const l = document.createElement('div');
    l.className = 'label';
    l.textContent = label;
    div.appendChild(l);
  }
  const body = document.createElement('div');
  body.textContent = text;
  div.appendChild(body);
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}

function setStatus(text) {
  statusLine.textContent = text || '';
}

function showConfirm(name, args) {
  if (currentConfirmBox) currentConfirmBox.remove();
  const box = document.createElement('div');
  box.className = 'confirm-box';

  const title = document.createElement('div');
  title.className = 'title';
  title.textContent = `Агент запрашивает действие: ${name}`;
  box.appendChild(title);

  const pre = document.createElement('pre');
  pre.textContent = JSON.stringify(args, null, 2);
  box.appendChild(pre);

  const actions = document.createElement('div');
  actions.className = 'actions';

  const yes = document.createElement('button');
  yes.className = 'primary';
  yes.textContent = 'Разрешить';
  yes.onclick = () => sendConfirm(true, box, yes, no);

  const no = document.createElement('button');
  no.className = 'danger';
  no.textContent = 'Отклонить';
  no.onclick = () => sendConfirm(false, box, yes, no);

  actions.appendChild(yes);
  actions.appendChild(no);
  box.appendChild(actions);
  log.appendChild(box);
  log.scrollTop = log.scrollHeight;
  currentConfirmBox = box;
}

async function sendConfirm(approved, box, yesBtn, noBtn) {
  yesBtn.disabled = true;
  noBtn.disabled = true;
  try {
    await fetch('/confirm', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, approved }),
    });
    addEntry(
      'Подтверждение',
      approved ? 'Вы разрешили действие.' : 'Вы отклонили действие.',
      'info'
    );
  } catch (err) {
    addEntry('Подтверждение', `Не удалось отправить ответ: ${err}`, 'error');
  } finally {
    box.remove();
    if (currentConfirmBox === box) currentConfirmBox = null;
  }
}

function handleEvent(ev) {
  switch (ev.type) {
    case 'task':
      addEntry('Задача', ev.task, 'step');
      break;
    case 'step':
      addEntry(
        `Шаг ${ev.step}`,
        ev.thought || (ev.tool_calls && ev.tool_calls.length
          ? `Вызов: ${ev.tool_calls.map(c => c.name).join(', ')}`
          : '(решение)'),
        'step'
      );
      break;
    case 'tool_result': {
      const summary = JSON.stringify(ev.result);
      const short = summary.length > 300 ? summary.slice(0, 300) + '…' : summary;
      addEntry(`Инструмент · ${ev.name}`, short, 'tool');
      break;
    }
    case 'confirm_request':
      showConfirm(ev.name, ev.args);
      break;
    case 'final':
      addEntry('Ответ агента', ev.answer, 'final');
      addEntry('Причина остановки', ev.stop, 'step');
      break;
    case 'done': {
      addEntry(
        'Готово',
        `Шагов: ${ev.stats.steps}, инструментов: ${ev.stats.tools.length}, ` +
        `подтверждений: ${ev.stats.confirmations}, токенов: ${ev.stats.tokens}.`,
        'info'
      );
      if (ev.outbox) {
        const div = document.createElement('div');
        div.className = 'entry info';
        const label = document.createElement('div');
        label.className = 'label';
        label.textContent = 'Пакет результата';
        const body = document.createElement('div');
        body.className = 'outbox';
        body.innerHTML = 'Информация о запросе сохранена в <code>' +
          ev.outbox.replace(/\\/g, '/') + '</code>';
        div.appendChild(label);
        div.appendChild(body);
        log.appendChild(div);
        log.scrollTop = log.scrollHeight;
      }
      finishStream();
      break;
    }
    case 'error':
      addEntry('Ошибка', ev.error, 'error');
      finishStream();
      break;
    default:
      addEntry('Событие', JSON.stringify(ev), 'step');
  }
}

function finishStream() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  sendBtn.disabled = false;
  setStatus('');
}

async function sendTask() {
  const task = taskInput.value.trim();
  if (!task) return;

  clearLog();
  taskInput.value = '';
  sendBtn.disabled = true;
  setStatus('Агент работает…');

  let resp;
  try {
    resp = await fetch('/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task }),
    });
  } catch (err) {
    addEntry('Ошибка', `Не удалось отправить задачу: ${err}`, 'error');
    sendBtn.disabled = false;
    setStatus('');
    return;
  }

  if (!resp.ok) {
    addEntry('Ошибка', `Сервер вернул ${resp.status}`, 'error');
    sendBtn.disabled = false;
    setStatus('');
    return;
  }

  const data = await resp.json();
  sessionId = data.session_id;

  if (eventSource) eventSource.close();
  eventSource = new EventSource(`/stream/${sessionId}`);

  eventSource.onmessage = (e) => {
    let ev;
    try {
      ev = JSON.parse(e.data);
    } catch {
      return;
    }
    handleEvent(ev);
  };

  eventSource.onerror = () => {
    addEntry('Ошибка', 'Соединение с сервером прервано.', 'error');
    finishStream();
  };
}

sendBtn.addEventListener('click', sendTask);
taskInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') sendTask();
});