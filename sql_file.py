import mysql.connector
import logging
from mysql.connector import Error
import csv


class SQLManager:
    def __init__(self, config, log_file='sql_queries.log'):
        self.config = config
        self.connection = None
        self.cursor = None
        self._setup_logging(log_file)

    def _setup_logging(self, log_file):
        logging.basicConfig(
            filename=log_file,
            level=logging.INFO,
            format='%(asctime)s | %(levelname)s | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        self.logger = logging.getLogger("SQLManager")

    def connect(self):
        try:
            self.connection = mysql.connector.connect(**self.config)
            self.cursor = self.connection.cursor(dictionary=True)
            self.logger.info("CONNECTED TO DATABASE")
        except Error as e:
            self.logger.error(f"CONNECTION FAILED: {e}")
            raise

    def disconnect(self):
        if self.cursor:
            self.cursor.close()
        if self.connection:
            self.connection.close()
            self.logger.info("DISCONNECTED")

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self.logger.error(f"RUNTIME ERROR: {exc_val}")
        self.disconnect()
        return False

    def _execute_query(self, query, params, fetch, return_id):
        try:
            self.logger.info(f"EXECUTE: {query} | PARAMS: {params}")
            self.cursor.execute(query, params or ())
            if fetch:
                return self.cursor.fetchall()
            self.connection.commit()
            if return_id:
                return self.cursor.lastrowid
            return self.cursor.rowcount
        except Error as e:
            self.logger.error(f"QUERY ERROR: {e}")
            self.connection.rollback()
            return None

    # === БАЗОВЫЕ CRUD  ===

    def create_table(self, name, columns):
        cols = ', '.join([f"{k} {v}" for k, v in columns.items()])
        query = f"CREATE TABLE IF NOT EXISTS {name} ({cols})"
        self._execute_query(query)

    def insert(self, table, data):
        columns = ', '.join(data.keys())
        placeholders = ', '.join(['%s'] * len(data))
        query = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"
        return self._execute_query(query, list(data.values()), return_id=True)

    def select(self, table, columns, where, order_by, limit,
               joins, group_by, having, offset,
               where_logic):

        self._reset_joins()

        query = f"SELECT {columns} FROM {table}"
        params = []

        if joins:
            for join_type, join_table, on_condition in joins:
                query += f" {self._add_join(join_table, on_condition, join_type)}"

        if where:
            where_clause, where_params = self._build_where_clause(where, where_logic)
            query += where_clause
            params.extend(where_params)

        if group_by:
            query += f" GROUP BY {group_by}"
            if having:
                query += f" HAVING {having}"

        if order_by:
            query += f" ORDER BY {order_by}"

        if limit is not None:
            query += f" LIMIT {int(limit)}"
        if offset is not None:
            query += f" OFFSET {int(offset)}"

        return self._execute_query(query, params, fetch=True)

    def update(self, table, data, where, where_logic):
        set_clause = ', '.join([f"{k} = %s" for k in data.keys()])
        where_clause, where_params = self._build_where_clause(where, where_logic)
        query = f"UPDATE {table} SET {set_clause}{where_clause}"
        params = list(data.values()) + where_params
        return self._execute_query(query, params)

    def delete_from(self, table, where, where_logic):
        where_clause, params = self._build_where_clause(where, where_logic)
        query = f"DELETE FROM {table}{where_clause}"
        return self._execute_query(query, params)

    # ========================
    #  СЛОЖНЫЕ ЗАПРОСЫ (JOIN + UNION)
    # ========================

    def _add_join(self, table, condition, join_type):
        return f"{join_type.upper()} JOIN {table} ON {condition}"

    def join(self, table, condition):
        self._current_joins.append(self._add_join(table, condition, 'INNER'))
        return self

    def left_join(self, table, condition):
        self._current_joins.append(self._add_join(table, condition, 'LEFT'))
        return self

    def right_join(self, table, condition):
        self._current_joins.append(self._add_join(table, condition, 'RIGHT'))
        return self

    def full_join(self, table, condition):
        # MySQL не поддерживает FULL JOIN нативно, эмулируем
        self._current_joins.append(f"/* FULL JOIN эмуляция: {table} ON {condition} */")
        return self

    def cross_join(self, table):
        self._current_joins.append(f"CROSS JOIN {table}")
        return self

    def _reset_joins(self):
        self._current_joins = []

    def union(self, query1, params1, query2, params2,
              all, order_by, limit):

        # Объединение результатов двух SELECT-запросов
        # all=True → UNION ALL (не убирает дубликаты, быстрее)

        union_type = "UNION ALL" if all else "UNION"
        final_query = f"({query1}) {union_type} ({query2})"

        if order_by:
            final_query += f" ORDER BY {order_by}"
        if limit:
            final_query += f" LIMIT {limit}"

        all_params = (params1 or []) + (params2 or [])
        return self._execute_query(final_query, all_params, fetch=True)

    # ========================
    # 🔹 ЗАДАНИЕ 2: РАСШИРЕННАЯ ФИЛЬТРАЦИЯ
    # ========================

    def _build_condition(self, key, value):
        # Если в ключе есть '__' — это расширенный оператор
        if '__' in key:
            col, op = key.rsplit('__', 1)
            op = op.upper()

            if op == 'IN' and isinstance(value, (list, tuple)):
                placeholders = ', '.join(['%s'] * len(value))
                return f"{col} IN ({placeholders})", list(value)
            elif op == 'NOT IN' and isinstance(value, (list, tuple)):
                placeholders = ', '.join(['%s'] * len(value))
                return f"{col} NOT IN ({placeholders})", list(value)
            elif op == 'LIKE':
                return f"{col} LIKE %s", [value]
            elif op == 'NOT LIKE':
                return f"{col} NOT LIKE %s", [value]
            elif op == 'IS NULL':
                return f"{col} IS NULL", []
            elif op == 'IS NOT NULL':
                return f"{col} IS NOT NULL", []
            elif op in ('>', '<', '>=', '<=', '!=', '<>'):
                return f"{col} {op} %s", [value]
            elif op in ('GTE', 'GT', 'LTE', 'LT', 'NE'):
                op_map = {'GTE': '>=', 'GT': '>', 'LTE': '<=', 'LT': '<', 'NE': '!='}
                return f"{col} {op_map[op]} %s", [value]
            else:
                # По умолчанию =
                return f"{col} = %s", [value]
        else:
            # Простое равенство
            if value is None:
                return f"{key} IS NULL", []
            else:
                return f"{key} = %s", [value]

    def _build_where_clause(self, conditions, logic):
        if not conditions:
            return "", []

        clauses = []
        params = []

        for key, value in conditions.items():
            clause, param_list = self._build_condition(key, value)
            clauses.append(clause)
            params.extend(param_list)

        where_str = " WHERE " + f" {logic} ".join(clauses)
        return where_str, params

    # 1. Вывод конкретного столбца в порядке убывания или возрастания
    def get_column_sorted(self, table, column, order, limit, distinct):
        order = order.upper()
        if order not in ('ASC', 'DESC'):
            self.logger.error(f"Неверный заказ: {order}")
            raise ValueError("Порядок элементов должен быть 'ASC' или 'DESC'.")

        distinct_clause = "DISTINCT " if distinct else ""
        query = f"SELECT {distinct_clause}{column} FROM {table} ORDER BY {column} {order}"

        if limit is not None:
            query += f" LIMIT {int(limit)}"

        return self._execute_query(query, fetch=True)

        # 2. Вывод диапазона строк по ID
    def get_rows_by_id_range(self, table, id_column, start_id, end_id, columns, order):
        query = f"SELECT {columns} FROM {table} WHERE {id_column} BETWEEN %s AND %s"
        query += f" ORDER BY {id_column} {order.upper()}"
        params = [start_id, end_id]
        return self._execute_query(query, params, fetch=True)

    # 3. Удаление диапазона строк по ID
    def delete_rows_by_id_range(self, table, id_column, start_id, end_id):
        query = f"DELETE FROM {table} WHERE {id_column} BETWEEN %s AND %s"
        params = [start_id, end_id]
        return self._execute_query(query, params)

    # 4. Вывод структуры таблицы
    def get_table_structure(self, table):
            # Используем INFORMATION_SCHEMA для совместимости и детализации
        query = """
            SELECT 
                COLUMN_NAME as 'Field',
                COLUMN_TYPE as 'Type',
                IS_NULLABLE as 'Null',
                COLUMN_KEY as 'Key',
                COLUMN_DEFAULT as 'Default',
                EXTRA as 'Extra'
            FROM INFORMATION_SCHEMA.COLUMNS 
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION
        """
        return self._execute_query(query, [table], fetch=True)

    # 5. Вывод строки, содержащей конкретное значение в конкретном столбце
    def get_row_by_value(self, table, column, value, columns, exact):
        if exact:
            query = f"SELECT {columns} FROM {table} WHERE {column} = %s"
            params = [value]
        else:
            query = f"SELECT {columns} FROM {table} WHERE {column} LIKE %s"
            params = [f"%{value}%"]

        return self._execute_query(query, params, fetch=True)

    # 6. Удаление таблицы
    def drop_table(self, table, if_exists):
        suffix = "IF EXISTS " if if_exists else ""
        query = f"DROP TABLE {suffix}{table}"
        result = self._execute_query(query)
        return result is not None

    # 7. Добавление и удаление нового столбца
    def add_column(self, table, column_name, column_definition, if_not_exists):
        suffix = "IF NOT EXISTS " if if_not_exists else ""
        query = f"ALTER TABLE {table} ADD COLUMN {suffix}{column_name} {column_definition}"
        result = self._execute_query(query)
        return result is not None

    def drop_column(self, table, column_name, if_exists):
        suffix = "IF EXISTS " if if_exists else ""
        query = f"ALTER TABLE {table} DROP COLUMN {suffix}{column_name}"
        result = self._execute_query(query)
        return result is not None

    # 8. Экспорт и импорт таблицы в CSV
    def export_to_csv(self, table, filepath, columns, delimiter, include_header, encoding):

        try:
            query = f"SELECT {columns} FROM {table}"
            data = self._execute_query(query, fetch=True)

            if data is None:
                return False

            if not data:
                self.logger.warning(f"Table {table} is empty, creating empty CSV")
                with open(filepath, 'w', newline='', encoding=encoding) as f:
                    pass
                return True

            with open(filepath, 'w', newline='', encoding=encoding) as f:
                writer = csv.writer(f, delimiter=delimiter)

                if include_header:
                    writer.writerow(data[0].keys())

                for row in data:
                    writer.writerow(row.values())

            self.logger.info(f"Exported {len(data)} rows to {filepath}")
            return True

        except Exception as e:
            self.logger.error(f"CSV EXPORT ERROR: {e}")
            return False

    def import_from_csv(self, filepath, table, columns, delimiter, encoding, batch_size):

        result = {'success': 0, 'failed': 0, 'errors': []}

        try:
            with open(filepath, 'r', encoding=encoding) as f:
                reader = csv.reader(f, delimiter=delimiter)

                # Чтение заголовка
                headers = next(reader)

                # Определение целевых столбцов
                if columns is None:
                    columns = headers
                else:
                    # Проверка соответствия количества
                    if len(columns) != len(headers):
                        raise ValueError(f"Column count mismatch: expected {len(headers)}, got {len(columns)}")

                # Подготовка запроса
                placeholders = ', '.join(['%s'] * len(columns))
                cols_str = ', '.join([f"`{col}`" for col in columns])
                query = f"INSERT INTO {table} ({cols_str}) VALUES ({placeholders})"

                # Пакетная вставка
                batch = []
                for row_num, row in enumerate(reader, start=2):  # start=2 т.к. первая строка - заголовок
                    if len(row) != len(columns):
                        result['errors'].append(f"Row {row_num}: column count mismatch")
                        result['failed'] += 1
                        continue

                    # Преобразование пустых строк в None для SQL NULL
                    cleaned_row = [None if v == '' else v for v in row]
                    batch.append(cleaned_row)

                    if len(batch) >= batch_size:
                        self.cursor.executemany(query, batch)
                        self.connection.commit()
                        result['success'] += len(batch)
                        batch = []

                # Обработка остатка
                if batch:
                    self.cursor.executemany(query, batch)
                    self.connection.commit()
                    result['success'] += len(batch)

                self.logger.info(f"Imported {result['success']} rows from {filepath}")
                return result

        except Exception as e:
            self.logger.error(f"CSV IMPORT ERROR: {e}")
            self.connection.rollback()
            result['errors'].append(str(e))
            result['failed'] = float('inf')
            return result