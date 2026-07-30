import math

from schema_loader import load_schema
from sql_parser import parse_sql
from query_analyzer import build_join_edges, classify_conditions, get_table_attributes, group_selection_conditions
from optimizer import choose_complete_plan


def display_cost(value):
    return math.floor(value + 0.5)


def print_operation(number, operation):
    operation_type = operation["operation"]

    if operation_type == "SELECTION":
        title = "SELECTION " + operation["relation"]
    elif operation_type == "JOIN":
        left = ",".join(operation["left_order"])
        if len(operation["left_order"]) > 1:
            left = "(" + left + ")"
        title = "JOIN " + left + " " + operation["right_table"]
    elif operation_type == "ORDER_BY":
        title = (
            "ORDER BY "
            + operation["attribute"]
            + " "
            + operation["direction"]
        )
    else:
        title = "PROJECTION"

    print("\n" + str(number) + ".")
    print(title)
    print("Algoritam:", operation["algorithm"])
    print(
        "Cena:",
        display_cost(operation["cost"]),
        "(" + str(display_cost(operation["algorithm_cost"])),
        "+",
        str(display_cost(operation["materialization_cost"])),
        "materijalizacija)",
    )


def main():
    schema = load_schema("schema.json")

    with open("query.sql", "r", encoding="utf-8") as file:
        sql = file.read()

    query = parse_sql(sql)

    selection_conditions, join_conditions = classify_conditions(query["where"])

    table_attributes = get_table_attributes(schema)

    grouped_selections = group_selection_conditions(selection_conditions, query["from"], table_attributes)

    join_edges = build_join_edges(join_conditions, query["from"], table_attributes)

    try:
        plan = choose_complete_plan(schema, query, grouped_selections, join_edges, table_attributes)
    except ValueError as error:
        print("Greska pri pravljenju plana:", error)
        return

    print("Najbolji plan evaluacije:")

    for number, operation in enumerate(plan["operations"], start=1):
        print_operation(number, operation)

    print("\nUkupna cena:", display_cost(plan["cost"]), "blok transfera")


if __name__ == "__main__":
    main()
