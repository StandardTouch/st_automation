import { useEffect, useRef } from 'react';

// One Escape press closes only the topmost open dialog. Every dialog used to listen on its
// own, so Escape on an email preview opened from a candidate profile closed both.
const stack = [];
let bound = false;

function onKey(e) {
  if (e.key === 'Escape' && stack.length) stack[stack.length - 1].current?.(e);
}

function push(entry) {
  stack.push(entry);
  if (!bound) { window.addEventListener('keydown', onKey); bound = true; }
  return () => {
    const i = stack.indexOf(entry);
    if (i >= 0) stack.splice(i, 1);
    if (!stack.length && bound) { window.removeEventListener('keydown', onKey); bound = false; }
  };
}

// Close a dialog with Escape. Shared <Modal> and <SlideOver> use it too, so every dialog
// behaves the same. The dialog opened last is the one that closes.
export function useEscapeClose(isOpen, onClose) {
  const ref = useRef(onClose);
  ref.current = onClose;
  useEffect(() => {
    if (!isOpen) return undefined;
    // The same ref object stays in the stack while open, so a re-render with a new onClose never changes the dialog's place.
    return push(ref);
  }, [isOpen]);
}
