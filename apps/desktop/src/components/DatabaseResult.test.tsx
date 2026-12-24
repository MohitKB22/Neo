import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ToolResult } from '@/lib/types';
import { DatabaseResults } from './DatabaseResult';

function result(tool: string, data: unknown, success = true): ToolResult {
  return {
    call_id: `call_${tool}`,
    tool_name: tool,
    success,
    data,
    error: null,
    error_code: null,
    duration_ms: 12,
    metadata: {},
    accessed_resources: [],
    truncated: false,
  };
}

describe('database results in a reply', () => {
  it('shows the rows, and the SQL on request', () => {
    render(
      <DatabaseResults
        results={[
          result('db.query', {
            database: 'shop',
            kind: 'sqlite',
            label: 'SQLite',
            read_only: true,
            generated: true,
            sql: 'SELECT name, total FROM orders',
            columns: ['name', 'total'],
            rows: [
              ['Asha Traders', 1200],
              ['Ravi', null],
            ],
            row_count: 2,
            truncated: false,
            duration_ms: 4,
          }),
          result('browser.search', { results: [] }),
        ]}
      />,
    );
    expect(screen.getByRole('columnheader', { name: 'total' })).toBeInTheDocument();
    expect(screen.getByText('Asha Traders')).toBeInTheDocument();
    expect(screen.getByText('null')).toBeInTheDocument();
    expect(screen.queryByText('SELECT name, total FROM orders')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Show SQL' }));
    expect(screen.getByText('SELECT name, total FROM orders')).toBeInTheDocument();
    expect(screen.getByText(/Written by the model on this computer/)).toBeInTheDocument();
  });

  it('shows a change with its SQL and nothing for failed steps', () => {
    render(
      <DatabaseResults
        results={[
          result('db.change', {
            database: 'shop',
            sql: "UPDATE orders SET status = 'paid' WHERE id = 7",
            statement: 'UPDATE',
            table: 'orders',
            rows_affected: 1,
            duration_ms: 3,
          }),
          result('db.query', null, false),
        ]}
      />,
    );
    expect(screen.getByText(/UPDATE changed 1 row in orders/)).toBeInTheDocument();
    expect(screen.getByText("UPDATE orders SET status = 'paid' WHERE id = 7")).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });
});
