import React, { useState } from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { Modal } from '../src/components/common/Modal';
import { SlideOver } from '../src/components/common/SlideOver';
import { useEscapeClose } from '../src/components/common/useEscapeClose';

const esc = () => fireEvent.keyDown(window, { key: 'Escape' });

function Nested({ onOuter, onInner }) {
  const [inner, setInner] = useState(false);
  return (
    <SlideOver isOpen onClose={onOuter} title="Profile">
      <button onClick={() => setInner(true)}>open preview</button>
      <Modal isOpen={inner} onClose={() => { onInner(); setInner(false); }} title="Preview"><p>body</p></Modal>
    </SlideOver>
  );
}

function Hooked({ onClose }) { useEscapeClose(true, onClose); return null; }

describe('Escape closes only the topmost dialog', () => {
  it('a preview opened over a profile closes alone, then the profile on the next press', () => {
    const outer = vi.fn(); const inner = vi.fn();
    render(<Nested onOuter={outer} onInner={inner} />);
    fireEvent.click(screen.getByText('open preview'));
    esc();
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
    esc();
    expect(outer).toHaveBeenCalledTimes(1);
  });

  it('with one dialog open Escape closes it', () => {
    const onClose = vi.fn();
    render(<Modal isOpen onClose={onClose} title="T"><p>x</p></Modal>);
    esc();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('a closed dialog ignores Escape', () => {
    const onClose = vi.fn();
    render(<Modal isOpen={false} onClose={onClose} title="T"><p>x</p></Modal>);
    esc();
    expect(onClose).not.toHaveBeenCalled();
  });

  it('a re-render with a new onClose does not move the dialog in the stack', () => {
    const a = vi.fn(); const b = vi.fn();
    const { rerender } = render(<><Hooked onClose={a} /><Hooked onClose={b} /></>);
    rerender(<><Hooked onClose={() => a()} /><Hooked onClose={b} /></>);
    esc();
    expect(b).toHaveBeenCalledTimes(1);
    expect(a).not.toHaveBeenCalled();
  });

  it('after the topmost unmounts the one below answers, and nothing is left listening when all are gone', () => {
    const a = vi.fn(); const b = vi.fn();
    const first = render(<Hooked onClose={a} />);
    const second = render(<Hooked onClose={b} />);
    second.unmount();
    esc();
    expect(a).toHaveBeenCalledTimes(1);
    first.unmount();
    esc();
    expect(a).toHaveBeenCalledTimes(1);
    expect(b).not.toHaveBeenCalled();
  });

  it('other keys do nothing', () => {
    const onClose = vi.fn();
    render(<Hooked onClose={onClose} />);
    fireEvent.keyDown(window, { key: 'Enter' });
    expect(onClose).not.toHaveBeenCalled();
  });
});
