import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GenericDestinationConfig, SendEmailConfig } from '../components/ConfigPanel';

vi.mock('../api/client', () => ({ api: new Proxy({}, { get: () => async () => [] }) }));
afterEach(cleanup);

function show(params: Record<string, unknown>) {
  const onChange = vi.fn();
  render(<GenericDestinationConfig nodeId="n1" onChange={onChange} params={params} />);
  return onChange;
}
const selectWith = (option: string) => screen.getByRole('option', { name: option }).closest('select') as HTMLSelectElement;

describe('Email destination form', () => {
  const email = { connector_type: 'email' };

  it('saves the names the step reads', () => {
    const onChange = show(email);
    fireEvent.change(screen.getByPlaceholderText(/rows processed/), { target: { value: 'Hello' } });
    expect(onChange).toHaveBeenLastCalledWith('n1', { body: 'Hello' });
    fireEvent.change(selectWith('xlsx'), { target: { value: 'none' } });
    expect(onChange).toHaveBeenLastCalledWith('n1', { attachment_format: 'none' });
  });

  it('shows what a step saved under the older names', () => {
    show({ ...email, body_text: 'Old text', attach_format: 'parquet' });
    expect(screen.getByDisplayValue('Old text')).toBeTruthy();
    expect(selectWith('xlsx').value).toBe('parquet');
  });

  it('lets an older message be cleared', () => {
    show({ ...email, body_text: 'Old text', body: '' });
    expect(screen.queryByDisplayValue('Old text')).toBeNull();
  });

  it('suggests no {{ }} text, which would stop the run', () => {
    const { container } = render(<GenericDestinationConfig nodeId="n1" onChange={vi.fn()} params={email} />);
    expect(container.innerHTML).not.toContain('{{');
  });
});

it('the Email form asks for a connection, not for a mail server', () => {
  show({ connector_type: 'email' });
  expect(screen.getByText(/cannot run without one/)).toBeTruthy();
  expect(screen.queryByPlaceholderText('smtp.gmail.com')).toBeNull();
  expect(screen.queryByText(/Enable TLS/)).toBeNull();
});

it('the Webhook form saves the names the step reads, and suggests no {{ }}', () => {
  const onChange = show({ connector_type: 'webhook', connection_id: 'c1' });
  const template = screen.getByPlaceholderText(/rows processed/) as HTMLTextAreaElement;
  expect(template.placeholder).not.toContain('{{');
  fireEvent.change(template, { target: { value: 'x' } });
  expect(onChange).toHaveBeenLastCalledWith('n1', { payload_template: 'x' });
  fireEvent.change(screen.getByPlaceholderText('whsec_...'), { target: { value: 'k' } });
  expect(onChange).toHaveBeenLastCalledWith('n1', { secret: 'k' });
  fireEvent.change(selectWith('text/plain'), { target: { value: 'text/plain' } });
  expect(onChange).toHaveBeenLastCalledWith('n1', { content_type: 'text/plain' });
});

it.each(['plain', 'html'])('the Send Email step suggests column names, not {{ }} (%s)', (body_type) => {
  const { container } = render(<SendEmailConfig nodeId="n1" onChange={vi.fn()} params={{ body_type }} />);
  expect(container.innerHTML).not.toContain('{{');
  expect(screen.getAllByPlaceholderText(/\{order_id\}/)).toHaveLength(2);
});

describe('API destination form', () => {
  const api = { connector_type: 'rest_api' };

  it('says that all rows go in one request until a batch size is given', () => {
    const onChange = show(api);
    const size = screen.getByPlaceholderText('All rows in one request') as HTMLInputElement;
    expect(size.value).toBe('');
    fireEvent.change(size, { target: { value: '50' } });
    expect(onChange).toHaveBeenLastCalledWith('n1', { batch_size: 50 });
  });

  it('has no batch size when each row is its own request', () => {
    show({ ...api, batch_mode: 'per_record' });
    expect(screen.queryByPlaceholderText('All rows in one request')).toBeNull();
  });
});
