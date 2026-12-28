// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { RenameConfig } from '../components/ConfigPanel';

afterEach(cleanup);

const show = (params: Record<string, unknown>) => {
  const onChange = vi.fn();
  const { container } = render(
    <RenameConfig params={params} nodeId="n1" onChange={onChange} columns={['id', 'name', 'amount']} />,
  );
  return { onChange, container };
};

describe('Rename settings', () => {
  it('names the columns a saved Rename drops', () => {
    show({ mappings: { amount: 'total' } });
    expect(screen.getByText('This step drops: id, name')).toBeTruthy();
  });

  it('says nothing is dropped when the others are kept, or nothing is renamed yet', () => {
    show({ mappings: { amount: 'total' }, keep_unmapped: true });
    expect(screen.queryByText(/This step drops/)).toBeNull();
    cleanup();
    show({ mappings: {} });
    expect(screen.queryByText(/This step drops/)).toBeNull();
  });

  it('turns the setting on without touching the renames', () => {
    const { onChange, container } = show({ mappings: { amount: 'total' } });
    fireEvent.click(container.querySelector('.rounded-full')!);
    expect(onChange).toHaveBeenCalledWith('n1', { keep_unmapped: true });
  });
});
