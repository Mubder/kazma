/* Shared shell menus. Popovers and dialogs use the browser's top layer, so
 * scrolling navigation and the composer cannot cover an open control. */
(() => {
    'use strict';
    const one = selector => document.querySelector(selector);
    let open = null;
    const items = menu => [...menu.querySelectorAll('[role="menuitem"],[role="menuitemradio"]')]
        .filter(item => !item.disabled && item.getClientRects().length);

    // A menu opened from a full-width sidebar control (the space switcher,
    // the account button) takes that control's width, so it lines up with
    // the column; the folded sidebar's icons keep the menu's own width.
    const MATCH_MIN = 160;

    function place(button, menu) {
        const b = button.getBoundingClientRect();
        const match = button.closest('.sidebar') && b.width >= MATCH_MIN;
        menu.style.width = match ? b.width + 'px' : '';
        const above = b.top > innerHeight / 2;
        menu.style.maxHeight = Math.max(44, (above ? b.top : innerHeight - b.bottom) - 18) + 'px';
        menu.style.top = (above ? b.top - menu.offsetHeight - 6 : b.bottom + 6) + 'px';
        const x = document.dir === 'rtl' ? b.right - menu.offsetWidth : b.left;
        menu.style.left = Math.max(8, Math.min(innerWidth - menu.offsetWidth - 8, x)) + 'px';
    }

    function close(restore) {
        if (!open) return;
        const { button, menu } = open;
        open = null;
        if (menu.matches(':popover-open')) menu.hidePopover();
        button.setAttribute('aria-expanded', 'false');
        if (restore && button.isConnected) button.focus({ preventScroll: true });
    }

    function install(button) {
        const menu = document.getElementById(button.getAttribute('aria-controls'));
        function show(last) {
            close(false);
            menu.showPopover();
            open = { button, menu };
            place(button, menu);
            button.setAttribute('aria-expanded', 'true');
            items(menu).at(last ? -1 : 0)?.focus();
        }
        button.addEventListener('click', () => open?.button === button ? close(true) : show(false));
        button.addEventListener('keydown', event => {
            if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
            event.preventDefault();
            show(event.key === 'ArrowUp');
        });
        menu.addEventListener('beforetoggle', event => {
            if (event.newState === 'closed' && open?.menu === menu) {
                open = null;
                button.setAttribute('aria-expanded', 'false');
            }
        });
        menu.addEventListener('keydown', event => {
            const keys = ['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight', 'Home', 'End'];
            if (event.key === 'Tab') { close(true); return; }
            if (!keys.includes(event.key)) return;
            event.preventDefault();
            event.stopPropagation();
            const rows = items(menu);
            const index = rows.indexOf(document.activeElement);
            const forward = event.key === 'ArrowDown' || event.key === (document.dir === 'rtl' ? 'ArrowLeft' : 'ArrowRight');
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1
                : (index + (forward ? 1 : -1) + rows.length) % rows.length;
            rows[next]?.focus();
        });
        menu.addEventListener('click', event => {
            const item = event.target.closest('[role^="menuitem"]');
            if (!item) return;
            close(true);
            if (item.getAttribute('aria-controls') === 'about-kazma') one('#about-kazma').showModal();
        }, true);
    }
    document.querySelectorAll('.shell-identity[aria-haspopup="menu"]').forEach(install);
    window.addEventListener('keydown', event => {
        if (event.key !== 'Escape' || !open) return;
        event.preventDefault();
        event.stopPropagation();
        close(true);
    }, true);
    window.addEventListener('resize', () => {
        if (open) place(open.button, open.menu);
    });
    window.addEventListener('kazma:shell-leave', () => {
        close(false);
        document.querySelectorAll('dialog.shell-dialog[open]').forEach(dialog => dialog.close());
    });

    // The title is replaced during navigation. Only show a shared marker
    // when the space response explicitly identifies this chat as shared.
    function showChatSpace() {
        const scope = window.kazmaSpace;
        const chip = one('.shared-chat-chip');
        if (!chip || !scope) return;
        const current = scope.spaces.find(space => space.id === scope.id);
        chip.hidden = !current || !!current.personal;
        chip.querySelector('bdi').textContent = chip.hidden ? '' : scope.label(current);
        chip.dataset.personColour = one('#space-switcher .person-dot').dataset.personColour || 'none';
    }
    showChatSpace();
    document.addEventListener('kazma:spaces', showChatSpace);
    window.addEventListener('kazma:shell-enter', showChatSpace);

    // Details are a read-only projection of the same composer and memory
    // answer. Do not start a second poll or read a different chat.
    const details = one('#chat-details');
    const CHAT_TITLE = '#chat-details-trigger .mobile-thread-name';
    function paintDetails() {
        const read = selector => one(selector)?.textContent.trim() || '';
        const field = key => details.querySelector('[data-detail="' + key + '"]');
        field('title').textContent = read(CHAT_TITLE);
        field('space').textContent = read('#space-name');
        field('kind').textContent = read('#space-kind');
        field('model').textContent = [read('.model-picker-provider'), read('.model-picker-model')].filter(Boolean).join(' · ');
        const memory = field('memory');
        const state = window.KazmaChat?.memoryChoiceState?.().state;
        const key = { 'confirmed-on': 'on', 'confirmed-off': 'off', pending: 'pending' }[state];
        memory.textContent = memory.dataset[key || 'unknown'];
        const modes = field('modes');
        const active = [...document.querySelectorAll('.capacity-pill[aria-pressed="true"]')];
        modes.textContent = active.map(el => el.textContent.trim()).join(' · ') || modes.dataset.none;
        for (const id of ['capacity-status', 'context-size', 'session-cost', 'session-tokens']) {
            field(id).textContent = read('#' + id);
        }
    }
    const observer = new MutationObserver(paintDetails);
    document.addEventListener('click', event => {
        const trigger = event.target.closest('#chat-details-trigger');
        if (!trigger || !details) return;
        trigger.focus();
        paintDetails();
        details.showModal();
        for (const sel of ['#chat-input-area', '#chat-details-trigger', '#space-switcher']) {
            const target = one(sel);
            if (target) observer.observe(target, { subtree: true, childList: true, characterData: true,
                attributes: true, attributeFilter: ['aria-pressed', 'data-chat-memory-state'] });
        }
    });
    details?.addEventListener('close', () => observer.disconnect());
    document.querySelectorAll('.shell-dialog').forEach(dialog => {
        dialog.addEventListener('click', event => {
            const r = dialog.getBoundingClientRect();
            if (event.target === dialog && (event.clientX < r.left || event.clientX > r.right ||
                event.clientY < r.top || event.clientY > r.bottom)) dialog.close();
        });
    });
})();
