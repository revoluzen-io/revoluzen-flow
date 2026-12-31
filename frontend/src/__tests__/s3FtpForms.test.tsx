import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GenericDestinationConfig, GenericSourceConfig } from '../components/ConfigPanel';
import { classifyIdempotency } from '../utils/idempotency';

vi.mock('../api/client', () => ({ api: new Proxy({}, { get: () => async () => [] }) }));
afterEach(cleanup);

function show(Form: typeof GenericDestinationConfig, params: Record<string, unknown>) {
  const onChange = vi.fn();
  render(<Form nodeId="n1" onChange={onChange} params={params} />);
  return onChange;
}
const selectWith = (option: string) => screen.getByRole('option', { name: option }).closest('select') as HTMLSelectElement;
const values = (select: HTMLSelectElement) => [...select.options].map((o) => o.value);

describe('FTP / SFTP forms', () => {
  const ftp = { connector_type: 'ftp', connection_id: 'c1', _connection_type: 'ftp' };

  it('saves the path and the format under the names the step reads', () => {
    const onChange = show(GenericDestinationConfig, { ...ftp, format: 'parquet' });
    fireEvent.change(screen.getByPlaceholderText('/uploads/results.csv'), { target: { value: '/up/o.parquet' } });
    expect(onChange).toHaveBeenLastCalledWith('n1', { remote_path: '/up/o.parquet' });
    fireEvent.change(selectWith('json'), { target: { value: 'json' } });
    expect(onChange).toHaveBeenLastCalledWith('n1', { format: 'json' });
  });

  it('shows what a step with no saved format does', () => {
    show(GenericDestinationConfig, ftp);
    expect(selectWith('json').value).toBe('csv');
    cleanup();
    show(GenericSourceConfig, ftp);
    expect(selectWith('json').value).toBe('auto');
  });

  it('leaves the protocol to the connection, and knows an sftp step', () => {
    show(GenericDestinationConfig, ftp);
    expect(screen.queryByRole('option', { name: 'sftp' })).toBeNull();
    cleanup();
    show(GenericDestinationConfig, { connector_type: 'sftp' });
    expect(selectWith('sftp').value).toBe('sftp');
  });
});

describe('S3 forms', () => {
  it('shows a key saved under the older name, and saves the new name', () => {
    const onChange = show(GenericSourceConfig, { connector_type: 's3', access_key: 'OLD', secret_key: '••••••••' });
    fireEvent.change(screen.getByDisplayValue('OLD'), { target: { value: 'NEW' } });
    expect(onChange).toHaveBeenLastCalledWith('n1', { access_key_id: 'NEW', access_key: '' });
    expect(screen.getByDisplayValue('••••••••')).toBeTruthy();
  });

  it('offers a file or a folder, and the pattern only for a folder', () => {
    show(GenericSourceConfig, { connector_type: 's3' });
    expect(values(selectWith('Read one file'))).toEqual(['read_file', 'read_folder']);
    expect(screen.queryByPlaceholderText('*.parquet')).toBeNull();
    cleanup();
    show(GenericSourceConfig, { connector_type: 's3', operation: 'read_folder' });
    expect(screen.getByPlaceholderText('*.parquet')).toBeTruthy();
  });

  it('says that a saved List objects step stops', () => {
    show(GenericSourceConfig, { connector_type: 's3', operation: 'list_objects' });
    expect(selectWith('Read one file').value).toBe('list_objects');
    expect(screen.getByRole('alert').textContent).toContain('the run stops');
  });

  it('has one File Format, with only the formats the step has', () => {
    const s3 = { connector_type: 's3', connection_id: 'c1', _connection_type: 's3' };
    show(GenericSourceConfig, s3);
    expect(screen.getAllByRole('option', { name: 'json' })).toHaveLength(1);
    expect(selectWith('jsonl').value).toBe('auto');
    cleanup();
    show(GenericDestinationConfig, s3);
    expect(values(selectWith('jsonl'))).toEqual(['parquet', 'csv', 'json', 'jsonl', 'excel', 'xml']);
    cleanup();
    show(GenericDestinationConfig, { ...s3, file_format: 'avro' });
    expect(screen.getByRole('alert').textContent).toContain('cannot write avro files');
  });

  it('offers no append, and explains a saved one', () => {
    show(GenericDestinationConfig, { connector_type: 's3', key: 'a.csv' });
    expect(screen.queryByRole('option', { name: 'append' })).toBeNull();
    cleanup();
    const onChange = show(GenericDestinationConfig, { connector_type: 's3', key: 'a.csv', write_mode: 'append' });
    fireEvent.click(screen.getByRole('button', { name: 'OK, replace the file' }));
    expect(onChange).toHaveBeenLastCalledWith('n1', { write_mode: '' });
  });
});

it('a re-run of an S3 or FTP destination replaces its file', () => {
  for (const connector_type of ['s3', 'ftp', 'sftp']) {
    expect(classifyIdempotency('destination', { connector_type })?.cls).toBe('replace');
  }
  expect(classifyIdempotency('s3_sink', { write_mode: 'append' })?.cls).toBe('replace');
  expect(classifyIdempotency('destination', { connector_type: 'database', mode: 'append' })?.cls).toBe('append_risky');
});
