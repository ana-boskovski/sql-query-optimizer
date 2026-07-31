import math

def round_expected_rows(value):
    if value <= 0:
        return 0
    return max(1, round(value))


def get_table_data(schema, table_name):
    for table in schema["schema"]["tables"]:
        if table["name"] == table_name:
            return table

    return None

def get_attribute_data(table_data, attribute_name):
    for attribute in table_data["attributes"]:
        if attribute["name"] == attribute_name:
            return attribute

    return None

def estimate_equality_selection(table_data, attribute_data):
    if attribute_data["unique"]:
        estimated_rows = 1
    else:
        estimated_rows = round_expected_rows(table_data["rowCount"] / attribute_data["distinctValues"])

    estimated_blocks = math.ceil(estimated_rows / table_data["rowsPerBlock"])

    return estimated_rows, estimated_blocks

def estimate_linear_scan_cost(table_data, unique_equality=False):
    if unique_equality:
        return math.ceil(table_data["blockCount"] / 2)

    return table_data["blockCount"]

def find_indexes(table_data, attribute_name, operator):
    found_indexes = []

    for index in table_data["indexes"]:
        if (index["type"] == "B_PLUS_TREE" and operator != "!=" and index["attributes"][0] == attribute_name):
            found_indexes.append(index)

        if index["type"] == "HASH" and operator == "=" and len(index["attributes"]) == 1 and index["attributes"][0] == attribute_name:
            found_indexes.append(index)

    return found_indexes

def estimate_hash_index_cost(estimated_rows):
    return 1.2 + estimated_rows

def effective_b_plus_tree_height(index):
    if index.get("internalNodesInMemory", False):
        return 1

    return index["treeHeight"]

def estimate_b_plus_tree_cost(index, estimated_rows, estimated_blocks, operator="="):
    if index["clustered"]:
        if operator in ["<", "<="]:
            return estimated_blocks

        return effective_b_plus_tree_height(index) + estimated_blocks

    if operator in ["<", "<="]:
        return estimated_rows

    return effective_b_plus_tree_height(index) + estimated_rows

def choose_best_access_method(linear_scan_cost, hash_cost, b_plus_tree_cost):

    best_method = "LINEAR_SCAN"
    best_cost = linear_scan_cost

    if hash_cost is not None and hash_cost < best_cost:
        best_method = "HASH"
        best_cost = hash_cost

    if b_plus_tree_cost is not None and b_plus_tree_cost < best_cost:
        best_method = "B_PLUS_TREE"
        best_cost = b_plus_tree_cost

    return best_method, best_cost

def estimate_range_selectivity(condition, attribute_data):
    minimum = attribute_data.get("min", attribute_data.get("minValue"))
    maximum = attribute_data.get("max", attribute_data.get("maxValue"))

    try:
        compared_value = float(condition["right"])
        minimum = float(minimum)
        maximum = float(maximum)
        distinct_values = int(attribute_data["distinctValues"])
    except (TypeError, ValueError):
        return None

    if distinct_values <= 0 or maximum < minimum:
        return None

    operator = condition["operator"]
    if maximum == minimum:
        comparisons = {
            "<": minimum < compared_value,
            "<=": minimum <= compared_value,
            ">": minimum > compared_value,
            ">=": minimum >= compared_value,
        }
        return 1 if comparisons[operator] else 0

    position = (
        (compared_value - minimum)
        / (maximum - minimum)
        * (distinct_values - 1)
    )
    if operator == "<":
        matching_values = position
    elif operator == "<=":
        matching_values = position + 1
    elif operator == ">":
        matching_values = (distinct_values - 1) - position
    else:
        matching_values = distinct_values - position

    matching_values = max(0, min(distinct_values, matching_values))
    return matching_values / distinct_values


def estimate_comparison_selection(table_data, attribute_data, condition):
    selectivity = estimate_range_selectivity(condition, attribute_data)
    if selectivity is None:
        # Bez min/max podataka pretpostavlja se da prolazi polovina redova.
        selectivity = 0.5

    estimated_rows = round_expected_rows(table_data["rowCount"] * selectivity)
    estimated_blocks = math.ceil(estimated_rows / table_data["rowsPerBlock"])

    return estimated_rows, estimated_blocks

def estimate_inequality_selection(table_data, attribute_data):
    equal_rows = round_expected_rows(table_data["rowCount"] / attribute_data["distinctValues"])
    estimated_rows = table_data["rowCount"] - equal_rows
    estimated_blocks = math.ceil(estimated_rows / table_data["rowsPerBlock"])

    return estimated_rows, estimated_blocks

def estimate_condition_selectivity(condition, attribute_data, row_count=None):
    operator = condition["operator"]

    if operator == "=":
        if attribute_data["unique"] and row_count is not None:
            return 1 / row_count
        return 1 / attribute_data["distinctValues"]

    if operator == "!=":
        return 1 - 1 / attribute_data["distinctValues"]

    if operator in ["<", ">", "<=", ">="]:
        selectivity = estimate_range_selectivity(condition, attribute_data)
        return 0.5 if selectivity is None else selectivity

    return 1

def estimate_combined_selection(table_data, conditions):
    combined_selectivity = 1

    for condition in conditions:
        attribute_name = condition["left"].split(".")[-1]
        attribute_data = get_attribute_data(table_data, attribute_name)
        condition_selectivity = estimate_condition_selectivity(condition, attribute_data, table_data["rowCount"])
        combined_selectivity *= condition_selectivity

    estimated_rows = round_expected_rows(table_data["rowCount"] * combined_selectivity)
    estimated_blocks = math.ceil(estimated_rows / table_data["rowsPerBlock"])

    return estimated_rows, estimated_blocks, combined_selectivity

def estimate_single_condition_access(table_data, attribute_data, condition):
    operator = condition["operator"]

    if operator == "=":
        estimated_rows, estimated_blocks = estimate_equality_selection(table_data, attribute_data)
    elif operator == "!=":
        estimated_rows, estimated_blocks = estimate_inequality_selection(table_data, attribute_data)
    elif operator in ["<", ">", "<=", ">="]:
        estimated_rows, estimated_blocks = estimate_comparison_selection(
            table_data, attribute_data, condition
        )
    else:
        return None

    unique_equality = operator == "=" and attribute_data["unique"]
    linear_scan_cost = estimate_linear_scan_cost(table_data, unique_equality)
    found_indexes = find_indexes(table_data, attribute_data["name"], operator)

    hash_cost = None
    b_plus_tree_cost = None
    hash_index_name = None
    b_plus_tree_index_name = None

    for index in found_indexes:
        if index["type"] == "HASH":
            current_cost = estimate_hash_index_cost(estimated_rows)

            if hash_cost is None or current_cost < hash_cost:
                hash_cost = current_cost
                hash_index_name = index["name"]

        elif index["type"] == "B_PLUS_TREE":
            current_cost = estimate_b_plus_tree_cost(index, estimated_rows, estimated_blocks, operator)

            if b_plus_tree_cost is None or current_cost < b_plus_tree_cost:
                b_plus_tree_cost = current_cost
                b_plus_tree_index_name = index["name"]

    best_method, best_cost = choose_best_access_method(linear_scan_cost, hash_cost, b_plus_tree_cost)

    result = {
        "method": best_method,
        "cost": best_cost,
        "estimated_rows": estimated_rows,
        "estimated_blocks": estimated_blocks
    }

    if best_method == "HASH":
        result["index"] = hash_index_name
    elif best_method == "B_PLUS_TREE":
        result["index"] = b_plus_tree_index_name

    return result


def estimate_conditions_result(table_data, conditions):
    selectivity = 1

    for condition in conditions:
        attribute_name = condition["left"].split(".")[-1]
        attribute_data = get_attribute_data(table_data, attribute_name)
        selectivity *= estimate_condition_selectivity(
            condition, attribute_data, table_data["rowCount"]
        )

    rows = round_expected_rows(table_data["rowCount"] * selectivity)
    blocks = math.ceil(rows / table_data["rowsPerBlock"])
    return rows, blocks


def estimate_composite_index_access(table_data, index, conditions):
    used_conditions = []

    if index["type"] not in ["HASH", "B_PLUS_TREE"]:
        return None

    for attribute_name in index["attributes"]:
        attribute_conditions = []

        for condition in conditions:
            condition_attribute = condition["left"].split(".")[-1]
            if condition_attribute == attribute_name:
                attribute_conditions.append(condition)

        chosen_condition = None

        for condition in attribute_conditions:
            if condition["operator"] == "=":
                chosen_condition = condition
                break

        if index["type"] == "HASH":
            if chosen_condition is None:
                return None
        elif chosen_condition is None:
            for condition in attribute_conditions:
                if condition["operator"] in ["<", ">", "<=", ">="]:
                    chosen_condition = condition
                    break

            if chosen_condition is None:
                break

        used_conditions.append(chosen_condition)

        if chosen_condition["operator"] != "=":
            break

    if not used_conditions:
        return None

    if (
        index["type"] == "HASH"
        and len(used_conditions) != len(index["attributes"])
    ):
        return None

    estimated_rows, estimated_blocks = estimate_conditions_result(
        table_data, used_conditions
    )

    if index["type"] == "HASH":
        cost = estimate_hash_index_cost(estimated_rows)
    else:
        last_operator = used_conditions[-1]["operator"]
        cost = estimate_b_plus_tree_cost(
            index, estimated_rows, estimated_blocks, last_operator
        )

    return {
        "method": index["type"],
        "index": index["name"],
        "cost": cost,
        "estimated_rows": estimated_rows,
        "estimated_blocks": estimated_blocks,
        "conditions_used_for_index": used_conditions,
    }

def choose_table_access(table_data, conditions):
    best_access = {
        "method": "LINEAR_SCAN",
        "cost": estimate_linear_scan_cost(table_data),
        "condition": None,
    }

    for condition in conditions:
        attribute_name = condition["left"].split(".")[-1]
        attribute_data = get_attribute_data(table_data, attribute_name)
        current_access = estimate_single_condition_access(table_data, attribute_data, condition)

        if current_access is not None:
            if current_access["cost"] < best_access["cost"]:
                best_access = current_access
                best_access["condition"] = condition

    for index in table_data["indexes"]:
        if len(index["attributes"]) <= 1:
            continue

        composite_access = estimate_composite_index_access(
            table_data, index, conditions
        )
        if (
            composite_access is not None
            and composite_access["cost"] < best_access["cost"]
        ):
            best_access = composite_access
            best_access["condition"] = composite_access[
                "conditions_used_for_index"
            ]

    return best_access

def estimate_join_size(left_rows, right_rows, left_distinct, right_distinct):
    """Procena ekvi-spajanja na osnovu broja razlicitih vrednosti."""
    if left_rows == 0 or right_rows == 0:
        return 0

    if left_distinct <= 0 or right_distinct <= 0:
        raise ValueError("Broj razlicitih vrednosti mora biti veci od nule.")

    return round_expected_rows((left_rows * right_rows) / max(left_distinct, right_distinct))

def estimate_nested_loop_join_cost(
    outer_rows, outer_blocks, inner_blocks, buffer_blocks
):
    if inner_blocks <= buffer_blocks:
        return outer_blocks + inner_blocks

    return outer_blocks + outer_rows * inner_blocks


def estimate_join_index_lookup_cost(
    inner_table_data, inner_attribute_data, index, attribute_names=None
):
    if attribute_names is None:
        attribute_names = [inner_attribute_data["name"]]

    combined_distinct = 1
    unique_lookup = False

    for attribute_name in attribute_names:
        attribute_data = get_attribute_data(inner_table_data, attribute_name)
        combined_distinct *= attribute_data["distinctValues"]
        if attribute_data["unique"]:
            unique_lookup = True

    if unique_lookup:
        matching_rows = 1
    else:
        matching_rows = round_expected_rows(
            inner_table_data["rowCount"]
            / min(inner_table_data["rowCount"], combined_distinct)
        )
    matching_blocks = math.ceil(matching_rows / inner_table_data["rowsPerBlock"])

    if index["type"] == "HASH":
        return 1.2 + matching_rows

    if index["type"] == "B_PLUS_TREE":
        if index["clustered"]:
            return effective_b_plus_tree_height(index) + matching_blocks

        return effective_b_plus_tree_height(index) + matching_rows

    return None

def estimate_index_nested_loop_cost(outer_rows, outer_blocks, lookup_cost):
    return outer_blocks + outer_rows * lookup_cost


def estimate_external_sort_cost(blocks, buffer_blocks, buffer_blocks_per_run=1):
    if blocks == 0:
        return 0

    if blocks <= buffer_blocks:
        return 0

    if buffer_blocks < 3:
        return math.inf

    merge_fan_in = math.floor(buffer_blocks / buffer_blocks_per_run) - 1
    merge_passes = math.ceil(math.log(blocks / buffer_blocks, merge_fan_in))

    return blocks * (2 * merge_passes + 1)
