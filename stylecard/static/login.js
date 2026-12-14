const form = document.getElementById('loginForm');
const password = document.getElementById('password');
const reveal = document.getElementById('revealPassword');
const error = document.getElementById('loginError');
const submit = form.querySelector('[type=submit]');

reveal.addEventListener('click', () => {
  const show = password.type === 'password';
  password.type = show ? 'text' : 'password';
  reveal.textContent = show ? '隐藏' : '显示';
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (submit.disabled) return;
  submit.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: password.value }),
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || '登录失败，请稍后重试');
    password.value = '';
    location.replace('/');
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
    submit.disabled = false;
    password.focus();
    password.select();
  }
});
