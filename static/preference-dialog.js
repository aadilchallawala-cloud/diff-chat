/* A native dialog keeps keyboard navigation and focus restoration in the browser. */
function preferenceDialog(id, title, markup) {
  const dialog = document.createElement('dialog');
  dialog.id = id;
  dialog.className = 'preference-dialog';
  dialog.setAttribute('aria-labelledby', `${id}-heading`);
  const head = element('div', 'preference-head');
  const heading = element('h2', '', title);
  heading.id = `${id}-heading`;
  const close = element('button', 'quiet-button', 'Close');
  close.type = 'button';
  close.addEventListener('click', () => dialog.close());
  head.append(heading, close);
  const body = element('div', 'preference-body');
  body.innerHTML = markup; // Static form markup supplied by the caller.
  const status = element('p', 'preference-status');
  status.setAttribute('role', 'status');
  dialog.append(head, body, status);
  document.body.append(dialog);
  return {dialog, body, status, show() {status.textContent = ''; dialog.showModal();}};
}
