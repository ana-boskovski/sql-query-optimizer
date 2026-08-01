import math

from schema_loader import load_schema
from sql_parser import parse_sql
from query_analyzer import build_join_edges, classify_conditions, get_table_attributes, group_selection_conditions
from optimizer import choose_complete_plan


def display_cost(value):
    rounded_value = round(value, 1)

    if rounded_value == int(rounded_value):
        return int(rounded_value)

    return rounded_value


ALGORITHM_NAMES = {
    "LINEAR_SCAN": "linearno skeniranje",
    "LINEAR_SCAN_WITH_PROJECTION": "linearno skeniranje uz projekciju",
    "HASH": "hes indeks",
    "B_PLUS_TREE": "B+ indeks",
    "NESTED_LOOP_JOIN": "nested-loop join",
    "BLOCK_NESTED_LOOP_JOIN": "block nested-loop join",
    "INDEX_NESTED_LOOP_JOIN": "index nested-loop join",
    "MERGE_JOIN": "merge join",
    "HASH_JOIN": "hash join",
    "EXTERNAL_MERGE_SORT": "spoljasnje merge sortiranje",
    "ALREADY_SORTED": "bez dodatnog sortiranja",
}


def format_conditions(conditions):
    formatted = []
    for condition in conditions:
        if "left" in condition:
            left = condition["left"]
            right = condition["right"]
        else:
            left = condition["left_table"] + "." + condition["left_attribute"]
            right = condition["right_table"] + "." + condition["right_attribute"]
        formatted.append(left + " " + condition["operator"] + " " + str(right))
    return " AND ".join(formatted)


def print_operation(number, operation):
    operation_type = operation["operation"]

    if operation_type == "SELECTION":
        title = "Selekcija nad tabelom " + operation["relation"]
    elif operation_type == "JOIN":
        left = ", ".join(operation["left_order"])
        if len(operation["left_order"]) > 1:
            left = "(" + left + ")"
        title = "Spajanje " + left + " i " + operation["right_table"]
    elif operation_type == "ORDER_BY":
        title = "Sortiranje po " + operation["attribute"] + " " + operation["direction"]
    else:
        title = "Projekcija: " + ", ".join(operation["attributes"])

    print(f"\n{number}. {title}")
    if operation.get("conditions"):
        print("   Uslov:", format_conditions(operation["conditions"]))
    if operation_type == "PROJECTION":
        if operation["algorithm"] == "LINEAR_SCAN_WITH_PROJECTION":
            print("   Pristup tabeli: linearno skeniranje")
    else:
        print("   Metoda:", ALGORITHM_NAMES.get(operation["algorithm"], operation["algorithm"]))

    algorithm_cost = display_cost(operation["algorithm_cost"])
    materialization_cost = display_cost(operation["materialization_cost"])
    total_cost = display_cost(operation["cost"])
    if materialization_cost:
        print(
            f"   Cena: {algorithm_cost} + {materialization_cost} "
            f"(materijalizacija) = {total_cost}"
        )
    else:
        print(f"   Cena: {total_cost}")

    print(
        f"   Rezultat: {operation['output_rows']} redova, "
        f"{operation['output_blocks']} blokova"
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

    print("Izabrani plan:")

    for number, operation in enumerate(plan["operations"], start=1):
        print_operation(number, operation)

    print("\nUkupna cena:", display_cost(plan["cost"]), "blok-transfera")


if __name__ == "__main__":
    main()
