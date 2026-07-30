def split_conditions(where_part):
    conditions = []
    start = 0
    in_string = False
    upper_where = where_part.upper()

    for position, character in enumerate(where_part):
        if character == "'":
            in_string = not in_string
            continue

        if in_string:
            continue

        if upper_where.startswith("AND", position):
            before = where_part[position - 1] if position > 0 else " "
            after_position = position + 3
            after = where_part[after_position] if after_position < len(where_part) else " "

            before_ok = not (before.isalnum() or before == "_")
            after_ok = not (after.isalnum() or after == "_")

            if before_ok and after_ok:
                conditions.append(where_part[start:position].strip())
                start = after_position

    conditions.append(where_part[start:].strip())
    return conditions


def parse_condition(condition):
    operators = ["<=", ">=", "!=", "=", "<", ">"]
    in_string = False

    for position, character in enumerate(condition):
        if character == "'":
            in_string = not in_string
            continue

        if in_string:
            continue

        for operator in operators:
            if condition.startswith(operator, position):
                left = condition[:position].strip()
                right = condition[position + len(operator):].strip()

                return {
                    "left": left,
                    "operator": operator,
                    "right": right
                }

    return None


def parse_order_by(order_by_part):
    parts = order_by_part.strip().split()

    attribute = parts[0]
    direction = "ASC"

    if len(parts) == 2:
        direction = parts[1].upper()

    return attribute, direction

def parse_from_tables(from_part):
    tables = []
    aliases = {}

    for table_entry in from_part.split(","):
        parts = table_entry.strip().split()
        table_name = parts[0]

        if len(parts) == 1:
            alias = table_name
        elif len(parts) == 2:
            alias = parts[1]
        else:
            alias = parts[2]

        tables.append(table_name)
        aliases[table_name] = table_name
        aliases[table_name.lower()] = table_name
        aliases[alias] = table_name
        aliases[alias.lower()] = table_name

    return tables, aliases


def normalize_qualified_name(value, aliases):
    if "." not in value:
        return value

    qualifier, attribute = value.split(".", 1)
    table_name = aliases.get(qualifier, aliases.get(qualifier.lower(), qualifier))
    return table_name + "." + attribute


def parse_sql(sql):

    sql = sql.strip()
    sql = sql.rstrip(";")
    upper_sql = sql.upper()

    select_pos = upper_sql.find("SELECT")
    from_pos = upper_sql.find("FROM")
    where_pos = upper_sql.find("WHERE")
    order_by_pos = upper_sql.find("ORDER BY")

    select_part = sql[select_pos + len("SELECT"):from_pos]
    select_part = select_part.strip()

    select_attributes = []

    for attr in select_part.split(","):
        select_attributes.append(attr.strip())

    if where_pos != -1:
        from_part = sql[from_pos + len("FROM"):where_pos].strip()
    elif order_by_pos != -1:
        from_part = sql[from_pos + len("FROM"):order_by_pos].strip()
    else:
        from_part = sql[from_pos + len("FROM"):].strip()
    from_tables, aliases = parse_from_tables(from_part)

    select_attributes = [
        normalize_qualified_name(attribute, aliases)
        for attribute in select_attributes
    ]

    if where_pos != -1 and order_by_pos != -1:
        where_part = sql[where_pos + len("WHERE"):order_by_pos].strip()
        where_cond = []
        for condition in split_conditions(where_part):
            parsed_condition = parse_condition(condition.strip())
            where_cond.append(parsed_condition)

        order_by_attr, order_by_direction = parse_order_by(sql[order_by_pos + len("ORDER BY"):])

    elif where_pos != -1 and order_by_pos == -1:
        where_part = sql[where_pos + len("WHERE"):].strip()
        where_cond = []
        for condition in split_conditions(where_part):
            parsed_condition = parse_condition(condition.strip())
            where_cond.append(parsed_condition)
        order_by_attr = None
        order_by_direction = None
    elif where_pos == -1 and order_by_pos != -1:
        where_cond = []
        order_by_attr, order_by_direction = parse_order_by(sql[order_by_pos + len("ORDER BY"):])
    else:
        where_cond = []
        order_by_attr = None
        order_by_direction = None

    for condition in where_cond:
        condition["left"] = normalize_qualified_name(
            condition["left"], aliases
        )
        condition["right"] = normalize_qualified_name(
            condition["right"], aliases
        )

    if order_by_attr is not None:
        order_by_attr = normalize_qualified_name(order_by_attr, aliases)

    return {
        "select": select_attributes,
        "from": from_tables,
        "where": where_cond,
        "order_by": order_by_attr,
        "order_by_direction": order_by_direction,
        "aliases": aliases
    }
