import { useLayoutEffect, useRef } from 'react';

/** A message box that is as tall as its text, up to `max` pixels, then scrolls. */
export function useGrowingBox(text: string, max = 200) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const box = ref.current;
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = `${Math.min(box.scrollHeight, max)}px`;
    box.style.overflowY = box.scrollHeight > max ? 'auto' : 'hidden';
  }, [text, max]);
  return ref;
}
