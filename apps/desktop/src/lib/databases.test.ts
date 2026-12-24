import { describe, expect, it } from 'vitest';
import { parseConnectionUrl, suggestName, toCsv, toTsv } from './databases';

describe('connection URLs', () => {
  it('reads a PostgreSQL URL, including the password and SSL mode', () => {
    expect(
      parseConnectionUrl(
        'postgresql://neo_reader:s%40cret@db.example.com:6543/shop?sslmode=require',
      ),
    ).toEqual({
      kind: 'postgres',
      host: 'db.example.com',
      port: '6543',
      database_name: 'shop',
      username: 'neo_reader',
      password: 's@cret',
      ssl_mode: 'require',
    });
  });

  it('fills the default port and understands MySQL and MariaDB', () => {
    expect(parseConnectionUrl('mysql://root@127.0.0.1/inventory')).toMatchObject({
      kind: 'mysql',
      port: '3306',
      database_name: 'inventory',
      username: 'root',
    });
    expect(parseConnectionUrl('mariadb+pymysql://u@h/db')).toMatchObject({ kind: 'mysql' });
    expect(parseConnectionUrl('postgres://u@h/db?sslmode=verify-full')).toMatchObject({
      ssl_mode: 'verify',
    });
  });

  it('reads a SQLite URL and ignores anything else', () => {
    expect(parseConnectionUrl('sqlite:////Users/me/expenses.sqlite')).toEqual({
      kind: 'sqlite',
      path: '/Users/me/expenses.sqlite',
    });
    expect(parseConnectionUrl('https://example.com')).toBeNull();
    expect(parseConnectionUrl('shop')).toBeNull();
  });
});

describe('names', () => {
  it('suggests a valid name from a database or file name', () => {
    expect(suggestName('shop')).toBe('shop');
    expect(suggestName('/Users/me/My Expenses.sqlite')).toBe('my_expenses');
    expect(suggestName('2024-sales.db')).toBe('db_2024_sales');
    expect(suggestName('')).toBe('');
  });
});

describe('exports', () => {
  it('quotes CSV fields and defuses spreadsheet formulas', () => {
    const csv = toCsv(
      ['name', 'note'],
      [
        ['Asha, Ltd', '=HYPERLINK("x")'],
        ['Ravi', null],
      ],
    );
    expect(csv).toBe('name,note\r\n"Asha, Ltd","\'=HYPERLINK(""x"")"\r\nRavi,');
  });

  it('copies as tab-separated text on one line per row', () => {
    expect(toTsv(['a', 'b'], [['x\ty', 2]])).toBe('a\tb\nx y\t2');
  });
});
