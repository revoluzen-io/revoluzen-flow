// @vitest-environment jsdom
/** The short model check, as the person connecting a model reads it. */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ModelCheckResult from '../components/ai/ModelCheckResult';
import type { AiModelCheck } from '../api/client';

afterEach(cleanup);

const check = (over: Partial<AiModelCheck>): AiModelCheck => ({
  provider: 'custom', model: 'm', status: 'ok', checked_at: '2026-12-25T10:00:00+00:00', kept: false,
  abilities: [], features: [{ feature: 'ask', label: 'Answer questions', state: 'ok', message: '' }], ...over,
});
const show = (c: AiModelCheck | null, onCheck = vi.fn()) => {
  render(<ModelCheckResult check={c} checking={false} error="" onCheck={onCheck} />);
  return onCheck;
};

describe('ModelCheckResult', () => {
  it('offers the check before one has run', () => {
    const onCheck = show(null);
    fireEvent.click(screen.getByText('Check this model'));
    expect(onCheck).toHaveBeenCalledTimes(1);
  });

  it('names the features a model is not a good fit for, and why', () => {
    show(check({
      status: 'limits',
      features: [
        { feature: 'ask', label: 'Answer questions', state: 'ok', message: '' },
        { feature: 'build', label: 'Build pipelines', state: 'not_fit', message: 'It could not write a correct pipeline. Choose a larger model.' },
      ],
    }));
    expect(screen.getByRole('heading').textContent).toBe('This model is not a good fit for 1 of 2 Flow Assistant features');
    expect(screen.getByText(/could not write a correct pipeline/)).toBeTruthy();
  });

  it('does not call a model unfit when it could not be reached', () => {
    show(check({
      status: 'unknown',
      abilities: [{ ability: 'tool_calling', label: 'x', state: 'unknown', detail: 'The provider refused the key.' }],
      features: [{ feature: 'ask', label: 'Answer questions', state: 'unknown', message: '' }],
    }));
    expect(screen.getByRole('heading').textContent).toBe('This model could not be fully checked');
    expect(screen.getByText('The provider refused the key.')).toBeTruthy();
    expect(screen.queryByText('Not a good fit')).toBeNull();
  });
});
