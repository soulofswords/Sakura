// Shared four-edge resizing for Companion and VTuber panels.
export function installPanelResize(panel, label) {
    if (!panel || panel.dataset.panelResize) return;
    const card = panel.querySelector('.modal-card');
    const host = card || panel;
    const target = () => card && !panel.classList.contains('studio-docked') ? card : panel;
    panel.dataset.panelResize = 'true';
    host.classList.add('studio-panel-resizable');
    const model = panel.id === 'expression-modal';
    const bounded = (value, min, max) => Math.max(min, Math.min(max, value));
    const apply = (rect, edge, delta) => {
        const element = target();
        const topBar = document.getElementById('top-bar');
        const topLimit = Math.max(8, (topBar?.getBoundingClientRect().bottom || 0) + 8);
        const minWidth = Math.min(260, innerWidth - 24);
        const minHeight = Math.min(240, innerHeight - topLimit - 12);
        let left = rect.left, right = rect.right, top = rect.top, bottom = rect.bottom;
        if (edge === 'left') left = bounded(left + delta, 12, right - minWidth);
        if (edge === 'right') right = bounded(right + delta, left + minWidth, innerWidth - 12);
        if (edge === 'top') top = bounded(top + delta, topLimit, bottom - minHeight);
        if (edge === 'bottom') bottom = bounded(bottom + delta, top + minHeight, innerHeight - 12);
        const width = bounded(right - left, minWidth, innerWidth - 24);
        const height = bounded(bottom - top, minHeight, innerHeight - topLimit - 12);
        left = bounded(left, 12, innerWidth - width - 12);
        top = bounded(top, topLimit, innerHeight - height - 12);
        for (const [key, value] of Object.entries({width: width + 'px', height: height + 'px', 'max-width': 'none', 'max-height': 'none'})) element.style.setProperty(key, value, 'important');
        if (element === panel) {
            for (const [key, value] of Object.entries({left: left + 'px', top: top + 'px', right: 'auto', bottom: 'auto'})) element.style.setProperty(key, value, 'important');
        }
    };
    for (const edge of ['left', 'right', 'top', 'bottom']) {
        const handle = document.createElement('button');
        handle.type = 'button';
        handle.className = 'studio-panel-resize studio-panel-resize-' + edge;
        if (model) handle.className += edge === 'bottom' ? ' model-panel-resize' : ' model-panel-resize-' + edge;
        handle.textContent = edge === 'left' || edge === 'right' ? '⋮' : '⋯';
        handle.setAttribute('aria-label', 'Resize ' + label + ' from ' + edge);
        handle.title = 'Drag to resize. Arrow keys also resize.';
        host.append(handle);
        let drag = null;
        const horizontal = edge === 'left' || edge === 'right';
        handle.addEventListener('pointerdown', event => {
            if (document.body.classList.contains('agent-mode')) return;
            drag = {rect: target().getBoundingClientRect(), start: horizontal ? event.clientX : event.clientY};
            handle.setPointerCapture(event.pointerId); event.preventDefault();
        });
        handle.addEventListener('pointermove', event => {
            if (drag) apply(drag.rect, edge, (horizontal ? event.clientX : event.clientY) - drag.start);
        });
        const finish = () => { drag = null; };
        handle.addEventListener('pointerup', finish);
        handle.addEventListener('pointercancel', finish);
        handle.addEventListener('lostpointercapture', finish);
        handle.addEventListener('keydown', event => {
            if (document.body.classList.contains('agent-mode')) return;
            const keys = horizontal ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown'];
            if (!keys.includes(event.key)) return;
            apply(target().getBoundingClientRect(), edge, event.key === keys[0] ? -24 : 24);
            event.preventDefault();
        });
    }
    window.addEventListener('resize', () => {
        if (target().style.width && target().getClientRects().length) apply(target().getBoundingClientRect(), 'bottom', 0);
    });
}
