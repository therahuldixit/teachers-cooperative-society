document.addEventListener('DOMContentLoaded', () => {
  // Persist dark/light mode matching westsideelectricalnw.com (dark-mode default)
  const savedTheme = localStorage.getItem('societyTheme');
  if (savedTheme === 'light') {
    document.body.classList.remove('dark-mode');
  } else {
    document.body.classList.add('dark-mode');
  }

  const toggleBtn = document.querySelector('.dark-mode-button');
  if (toggleBtn) {
    toggleBtn.addEventListener('click', () => {
      document.body.classList.toggle('dark-mode');
      const isDark = document.body.classList.contains('dark-mode');
      localStorage.setItem('societyTheme', isDark ? 'dark' : 'light');
    });
  }

  // Mobile nav toggle
  window.toggleNav = function () {
    const btn = document.getElementById('menu-button');
    const menu = document.querySelector('.navbar-menu');
    if (btn && menu) {
      btn.classList.toggle('is-active');
      menu.classList.toggle('open');
    }
  };

  // FAQ accordions
  document.querySelectorAll('.faq-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const item = btn.closest('.faq-item');
      if (item) item.classList.toggle('open');
    });
  });

  // Handler panel tabs
  const tabBtns = document.querySelectorAll('[data-tab-target]');
  const tabPanes = document.querySelectorAll('[data-tab-pane]');
  tabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.getAttribute('data-tab-target');
      tabBtns.forEach((b) => b.classList.remove('active'));
      btn.classList.add('active');
      tabPanes.forEach((pane) => {
        pane.style.display = pane.getAttribute('data-tab-pane') === target ? 'block' : 'none';
      });
    });
  });

  // Show / Hide password toggles
  document.querySelectorAll('.toggle-password-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      const wrap = btn.closest('.password-wrap');
      const input = wrap ? wrap.querySelector('input') : null;
      if (!input) return;
      const isHidden = input.type === 'password';
      input.type = isHidden ? 'text' : 'password';
      const showLbl = btn.getAttribute('data-show-label') || 'Show password';
      const hideLbl = btn.getAttribute('data-hide-label') || 'Hide password';
      btn.setAttribute('aria-label', isHidden ? hideLbl : showLbl);
      btn.setAttribute('title', isHidden ? hideLbl : showLbl);
      const eyeOpen = btn.querySelector('[data-eye-open]');
      const eyeClosed = btn.querySelector('[data-eye-closed]');
      if (eyeOpen && eyeClosed) {
        eyeOpen.style.display = isHidden ? 'none' : 'block';
        eyeClosed.style.display = isHidden ? 'block' : 'none';
      }
    });
  });

  // Real-time Server-Sent Events (SSE) live sync
  const liveRole = document.body.getAttribute('data-live-role');
  const liveUserId = document.body.getAttribute('data-live-user-id') || '';
  if (liveRole && typeof EventSource !== 'undefined') {
    let toastStack = null;

    function showLiveToast(title, detail, canReload) {
      if (!toastStack) {
        toastStack = document.createElement('div');
        toastStack.className = 'live-toast-stack';
        document.body.appendChild(toastStack);
      }
      const card = document.createElement('div');
      card.className = 'live-toast';
      const strong = document.createElement('strong');
      strong.textContent = title || 'Live Update';
      card.appendChild(strong);
      if (detail) {
        const div = document.createElement('div');
        div.textContent = detail;
        card.appendChild(div);
      }
      const actions = document.createElement('div');
      actions.className = 'live-toast-actions';
      if (canReload) {
        const refBtn = document.createElement('button');
        refBtn.type = 'button';
        refBtn.textContent = 'Refresh View';
        refBtn.addEventListener('click', () => window.location.reload());
        actions.appendChild(refBtn);
      }
      const disBtn = document.createElement('button');
      disBtn.type = 'button';
      disBtn.className = 'dismiss';
      disBtn.textContent = 'Dismiss';
      disBtn.addEventListener('click', () => card.remove());
      actions.appendChild(disBtn);
      card.appendChild(actions);
      toastStack.appendChild(card);
      setTimeout(() => {
        if (card.parentNode) card.remove();
      }, 9000);
    }

    function appendLiveActivity(ev) {
      const feed = document.getElementById('live-activity-list');
      if (!feed) return;
      const item = document.createElement('div');
      item.className = 'live-feed-item';
      const left = document.createElement('div');
      const badge = document.createElement('span');
      badge.className = 'badge';
      badge.style.marginRight = '6px';
      badge.textContent = ev.event_type || 'event';
      const strong = document.createElement('strong');
      strong.textContent = ev.title || '';
      left.appendChild(badge);
      left.appendChild(strong);
      if (ev.detail) {
        const det = document.createElement('div');
        det.style.fontSize = '12px';
        det.style.opacity = '0.8';
        det.style.marginTop = '2px';
        det.textContent = ev.detail;
        left.appendChild(det);
      }
      const ts = document.createElement('span');
      ts.style.fontSize = '12px';
      ts.style.opacity = '0.7';
      ts.style.whiteSpace = 'nowrap';
      ts.textContent = ev.created_at || 'just now';
      item.appendChild(left);
      item.appendChild(ts);
      const emptyP = feed.querySelector('p');
      if (emptyP) emptyP.remove();
      feed.prepend(item);
      while (feed.children.length > 10) {
        feed.removeChild(feed.lastElementChild);
      }
    }

    async function syncLiveCounts() {
      try {
        const res = await fetch('/api/live-snapshot', { cache: 'no-store' });
        if (!res.ok) return;
        const data = await res.json();
        document.querySelectorAll('[data-live-count]').forEach((el) => {
          const key = el.getAttribute('data-live-count');
          if (key in data) {
            const val = Number(data[key]);
            el.textContent = String(val);
            if (key === 'pending_subs' || key === 'pending_teachers' || key === 'open_inquiries') {
              el.style.display = val > 0 ? 'inline-block' : 'none';
            }
          }
        });
        document.querySelectorAll('[data-live-kpi]').forEach((el) => {
          const key = el.getAttribute('data-live-kpi');
          if (key === 'subs_ratio' && 'pending_subs' in data && 'total_subs' in data) {
            el.textContent = `${data.pending_subs} / ${data.total_subs}`;
          } else if (key === 'teachers_ratio' && 'unverified_teachers' in data && 'total_teachers' in data) {
            el.textContent = `${data.unverified_teachers} / ${data.total_teachers}`;
          } else if (key in data) {
            el.textContent = String(data[key]);
          }
        });
      } catch (_err) {
        // Ignore transient network hiccups
      }
    }

    const sse = new EventSource('/api/events/stream');
    sse.addEventListener('society_event', (msg) => {
      try {
        const ev = JSON.parse(msg.data);
        syncLiveCounts();
        if (liveRole === 'admin') {
          appendLiveActivity(ev);
          showLiveToast(ev.title, ev.detail, true);
        } else {
          const forEveryone = ev.target_role === 'all';
          const forMe = ev.target_user_id && String(ev.target_user_id) === String(liveUserId);
          if (forEveryone || forMe) {
            showLiveToast(ev.title, ev.detail, true);
          }
        }
      } catch (_err) {
        // Ignore malformed event payload
      }
    });
    sse.onerror = () => {
      const ind = document.getElementById('live-indicator');
      if (ind) ind.style.opacity = '0.55';
    };
    sse.onopen = () => {
      const ind = document.getElementById('live-indicator');
      if (ind) ind.style.opacity = '1';
    };
  }
});
