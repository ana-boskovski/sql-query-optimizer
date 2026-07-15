def is_constant(value):
    if value.startswith("'") and value.endswith("'"):
        return True

    try:
        float(value)
        return True
    except ValueError:
        return False


def classify_conditions(conditions):
    selection_conditions = []
    join_conditions = []

    for condition in conditions:
        if is_constant(condition["right"]):
            selection_conditions.append(condition)
        else:
            join_conditions.append(condition)

    return selection_conditions, join_conditions


def get_table_and_attribute(attribute, from_tables, table_attr):
    if "." in attribute:
        parts = attribute.split(".")
        return parts[0], parts[1]

    for table_name in from_tables:
        if attribute in table_attr[table_name]:
            return table_name, attribute

    return None, attribute


def get_table_attributes(schema):
    table_attr = {}

    for table in schema["schema"]["tables"]:
        table_attr[table["name"]] = []

        for attr in table["attributes"]:
            table_attr[table["name"]].append(attr["name"])

    return table_attr


def group_selection_conditions(selection_conditions, from_tables, table_attr):
    grouped_conditions = {}

    for condition in selection_conditions:
        table_name, attribute_name = get_table_and_attribute(condition["left"], from_tables, table_attr)

        if table_name not in grouped_conditions:
            grouped_conditions[table_name] = []

        grouped_conditions[table_name].append(condition)

    return grouped_conditions


def build_join_edges(join_conditions, from_tables, table_attr):
    join_edges = []

    for condition in join_conditions:
        left_table, left_attribute = get_table_and_attribute(condition["left"], from_tables, table_attr)
        right_table, right_attribute = get_table_and_attribute(condition["right"], from_tables, table_attr)

        join_edges.append({
            "left_table": left_table,
            "left_attribute": left_attribute,
            "right_table": right_table,
            "right_attribute": right_attribute,
            "operator": condition["operator"]
        })

    return join_edges
