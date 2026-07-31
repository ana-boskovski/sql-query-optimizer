import copy
from itertools import permutations
import math
from estimator import choose_table_access,estimate_combined_selection,estimate_condition_selectivity,estimate_external_sort_cost,estimate_index_nested_loop_cost,estimate_join_index_lookup_cost,estimate_join_size,estimate_nested_loop_join_cost,get_attribute_data,get_table_data


def qualified_name(table_name, attribute_name):
    return table_name + "." + attribute_name


def initial_distinct_values(table_data, estimated_rows, conditions):
    distinct_values = {}
    attribute_selectivities = {}
    equality_attributes = set()

    for attribute in table_data["attributes"]:
        qualified = qualified_name(table_data["name"], attribute["name"])
        distinct_values[qualified] = min(attribute["distinctValues"], estimated_rows)

    for condition in conditions:
        attribute_name = condition["left"].split(".")[-1]
        attribute_data = get_attribute_data(table_data, attribute_name)

        if condition["operator"] == "=":
            equality_attributes.add(attribute_name)
        else:
            selectivity = estimate_condition_selectivity(
                condition, attribute_data, table_data["rowCount"]
            )
            attribute_selectivities[attribute_name] = (
                attribute_selectivities.get(attribute_name, 1) * selectivity
            )

    for attribute_name in equality_attributes:
        qualified = qualified_name(table_data["name"], attribute_name)
        distinct_values[qualified] = 1

    for attribute_name, selectivity in attribute_selectivities.items():
        if attribute_name not in equality_attributes:
            attribute_data = get_attribute_data(table_data, attribute_name)
            qualified = qualified_name(table_data["name"], attribute_name)
            distinct_values[qualified] = max(
                1,
                min(
                    estimated_rows,
                    math.ceil(attribute_data["distinctValues"] * selectivity),
                ),
            )

    return distinct_values


def clustered_order(table_data):
    for index in table_data["indexes"]:
        if index["type"] == "B_PLUS_TREE" and index["clustered"]:
            return qualified_name(table_data["name"], index["attributes"][0])

    return None


def access_order(table_data, access, has_conditions):
    order = clustered_order(table_data)
    if order is None:
        return None, None

    if not has_conditions:
        return order, "BOTH"

    if access["method"] == "LINEAR_SCAN":
        return order, "ASC"

    if access["method"] == "B_PLUS_TREE":
        selected_index = next(
            (
                index
                for index in table_data["indexes"]
                if index["name"] == access.get("index")
            ),
            None,
        )
        if selected_index is not None and selected_index["clustered"]:
            return order, "BOTH"

    return None, None


def input_label(input_data):
    if len(input_data["tables"]) == 1:
        table_name = next(iter(input_data["tables"]))
        if input_data.get("selection_conditions"):
            return table_name + " (nakon selekcije)"
        return table_name

    return "medjurezultat[" + " JOIN ".join(input_data["order"]) + "]"


def build_base_plan(schema, table_name, conditions):
    table_data = get_table_data(schema, table_name)
    rows_per_block = table_data["rowsPerBlock"]

    if conditions:
        rows, _, selectivity = estimate_combined_selection(
            table_data, conditions
        )
        blocks = math.ceil(rows / rows_per_block)
        access = choose_table_access(table_data, conditions)
        materialization_cost = blocks
        operation_cost = access["cost"] + materialization_cost

        operations = [
            {
                "operation": "SELECTION",
                "relation": table_name,
                "algorithm": access["method"],
                "conditions": conditions,
                "index": access.get("index"),
                "selectivity": selectivity,
                "algorithm_cost": access["cost"],
                "materialization_cost": materialization_cost,
                "cost": operation_cost,
                "output_rows": rows,
                "output_blocks": blocks,
            }
        ]
    else:
        rows = table_data["rowCount"]
        blocks = table_data["blockCount"]
        operation_cost = 0
        operations = []

    sorted_on, sorted_direction = access_order(
        table_data,
        access if conditions else None,
        bool(conditions),
    )

    return {
        "tables": {table_name},
        "order": [table_name],
        "rows": rows,
        "blocks": blocks,
        "rows_per_block": rows_per_block,
        "distinct_values": initial_distinct_values(
            table_data, rows, conditions
        ),
        "sorted_on": sorted_on,
        "sorted_direction": sorted_direction,
        "selection_conditions": conditions,
        "operations": operations,
        "cost": operation_cost,
    }


def find_connecting_join_conditions(join_conditions, joined_tables, added_table_name):
    connecting = []

    for join_condition in join_conditions:
        if join_condition["left_table"] in joined_tables and join_condition["right_table"] == added_table_name:
            connecting.append(join_condition)
        elif join_condition["right_table"] in joined_tables and join_condition["left_table"] == added_table_name:
            connecting.append(join_condition)

    return connecting


def orient_join_condition(join_condition, joined_tables, added_table_name):
    if join_condition["left_table"] in joined_tables and join_condition["right_table"] == added_table_name:
        return (
            join_condition["left_table"],
            join_condition["left_attribute"],
            join_condition["right_table"],
            join_condition["right_attribute"],
        )

    return (
        join_condition["right_table"],
        join_condition["right_attribute"],
        join_condition["left_table"],
        join_condition["left_attribute"],
    )


def estimate_result_rows(left_input, right_input, connecting_join_conditions, added_table_name):
    join_condition = connecting_join_conditions[0]

    if join_condition["operator"] == "=":
        left_table, left_attribute, right_table, right_attribute = orient_join_condition(
            join_condition, left_input["tables"], added_table_name
        )
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        return estimate_join_size(
            left_input["rows"],
            right_input["rows"],
            left_input["distinct_values"][left_name],
            right_input["distinct_values"][right_name],
        )

    # Prezentacije ne daju formulu za velicinu nejednakosnog spoja.
    # Zato koristimo sigurnu gornju granicu: kartezijanski proizvod.
    return left_input["rows"] * right_input["rows"]


def calculate_sort_cost(blocks, buffer_blocks):
    return estimate_external_sort_cost(blocks, buffer_blocks)



def hash_join_details(left_blocks, right_blocks, buffer_blocks):
    if buffer_blocks < 3:
        return None

    build_blocks = min(left_blocks, right_blocks)
    total_blocks = left_blocks + right_blocks

    if build_blocks <= buffer_blocks:
        return {
            "cost": total_blocks,
            "partitions": 1,
            "recursive": False,
        }

    partition_count = math.ceil(
        math.ceil(build_blocks / buffer_blocks) * 1.2
    )

    if buffer_blocks > partition_count + 1:
        return {
            "cost": 3 * total_blocks + 4 * partition_count,
            "partitions": partition_count,
            "recursive": False,
        }

    fan_out = buffer_blocks - 1
    partition_passes = max(
        1, math.ceil(math.log(build_blocks / buffer_blocks, fan_out))
    )

    return {
        "cost": 2 * total_blocks * partition_passes + total_blocks,
        "partitions": partition_count,
        "recursive": True,
    }


def find_join_indexes(table_data, join_attribute, selection_conditions):
    equality_conditions = {
        condition["left"].split(".")[-1]: condition
        for condition in selection_conditions
        if condition["operator"] == "="
    }
    applicable = []

    for index in table_data["indexes"]:
        if index["type"] == "B_PLUS_TREE":
            if index["attributes"][0] != join_attribute:
                continue

            used_attributes = [join_attribute]
            for attribute_name in index["attributes"][1:]:
                if attribute_name not in equality_conditions:
                    break
                used_attributes.append(attribute_name)

            applicable.append((index, used_attributes))

        elif index["type"] == "HASH":
            covered = True
            used_attributes = []

            for attribute_name in index["attributes"]:
                if attribute_name == join_attribute:
                    used_attributes.append(attribute_name)
                elif attribute_name in equality_conditions:
                    used_attributes.append(attribute_name)
                else:
                    covered = False
                    break

            if covered:
                applicable.append((index, used_attributes))

    return applicable


def join_candidates(
    schema, left_input, right_input, join_condition, buffer_blocks
):
    added_table_name = next(iter(right_input["tables"]))

    left_table, left_attribute, right_table, right_attribute = orient_join_condition(
        join_condition, left_input["tables"], added_table_name
    )
    candidates = []
    left_label = input_label(left_input)
    right_label = input_label(right_input)

    left_outer_cost = estimate_nested_loop_join_cost(
        left_input["rows"], left_input["blocks"], right_input["blocks"], buffer_blocks
    )
    right_outer_cost = estimate_nested_loop_join_cost(
        right_input["rows"], right_input["blocks"], left_input["blocks"], buffer_blocks
    )
    candidates.append(
        {
            "algorithm": "NESTED_LOOP_JOIN",
            "algorithm_cost": min(left_outer_cost, right_outer_cost),
            "outer": left_label if left_outer_cost <= right_outer_cost else right_label,
            "inner": right_label if left_outer_cost <= right_outer_cost else left_label,
        }
    )

    if buffer_blocks >= 3:
        left_block_cost = left_input["blocks"] + math.ceil(
            left_input["blocks"] / (buffer_blocks - 2)
        ) * right_input["blocks"]
        right_block_cost = right_input["blocks"] + math.ceil(
            right_input["blocks"] / (buffer_blocks - 2)
        ) * left_input["blocks"]
        candidates.append(
            {
                "algorithm": "BLOCK_NESTED_LOOP_JOIN",
                "algorithm_cost": min(left_block_cost, right_block_cost),
                "outer": left_label if left_block_cost <= right_block_cost else right_label,
                "inner": right_label if left_block_cost <= right_block_cost else left_label,
            }
        )

    if join_condition["operator"] == "=":
        right_table_data = get_table_data(schema, right_table)
        right_attribute_data = get_attribute_data(right_table_data, right_attribute)
        indexes = find_join_indexes(
            right_table_data,
            right_attribute,
            right_input["selection_conditions"],
        )

        for index, index_attributes in indexes:
            lookup_cost = estimate_join_index_lookup_cost(
                right_table_data,
                right_attribute_data,
                index,
                index_attributes,
            )
            cost = estimate_index_nested_loop_cost(
                left_input["rows"], left_input["blocks"], lookup_cost
            )
            candidates.append(
                {
                    "algorithm": "INDEX_NESTED_LOOP_JOIN",
                    "algorithm_cost": cost,
                    "outer": left_label,
                    "inner": right_label,
                    "index": index["name"],
                    "index_attributes": index_attributes,
                    "absorbs_inner_selection": bool(
                        right_input["selection_conditions"]
                    ),
                    "inner_selection_conditions": right_input[
                        "selection_conditions"
                    ],
                }
            )

        if buffer_blocks >= 3:
            left_name = qualified_name(left_table, left_attribute)
            right_name = qualified_name(right_table, right_attribute)
            left_is_sorted = (
                left_input["sorted_on"] == left_name
                and left_input["sorted_direction"] == "ASC"
            )
            right_is_sorted = (
                right_input["sorted_on"] == right_name
                and right_input["sorted_direction"] == "ASC"
            )
            left_sort_cost = (
                0
                if left_is_sorted
                else calculate_sort_cost(
                    left_input["blocks"], buffer_blocks
                )
            )
            right_sort_cost = (
                0
                if right_is_sorted
                else calculate_sort_cost(
                    right_input["blocks"], buffer_blocks
                )
            )
            merge_cost = (
                left_sort_cost
                + right_sort_cost
                + left_input["blocks"]
                + right_input["blocks"]
            )

            if not math.isinf(merge_cost):
                candidates.append(
                    {
                        "algorithm": "MERGE_JOIN",
                        "algorithm_cost": merge_cost,
                        "left_sort_cost": left_sort_cost,
                        "right_sort_cost": right_sort_cost,
                        "outer": left_label,
                        "inner": right_label,
                    }
                )

        hash_details = hash_join_details(
            left_input["blocks"], right_input["blocks"], buffer_blocks
        )
        if hash_details is not None:
            candidates.append(
                {
                    "algorithm": "HASH_JOIN",
                    "algorithm_cost": hash_details["cost"],
                    "partitions": hash_details["partitions"],
                    "recursive": hash_details["recursive"],
                    "build": left_label
                    if left_input["blocks"] <= right_input["blocks"]
                    else right_label,
                    "probe": right_label
                    if left_input["blocks"] <= right_input["blocks"]
                    else left_label,
                }
            )

    return candidates



def find_join_conditions_between_inputs(join_conditions, left_tables, right_tables):
    return [join_condition for join_condition in join_conditions if (join_condition["left_table"] in left_tables and join_condition["right_table"] in right_tables) or (join_condition["right_table"] in left_tables and join_condition["left_table"] in right_tables)]


def orient_join_condition_between_inputs(join_condition, left_tables, right_tables):
    if join_condition["left_table"] in left_tables and join_condition["right_table"] in right_tables:
        return join_condition["left_table"], join_condition["left_attribute"], join_condition["right_table"], join_condition["right_attribute"]
    return join_condition["right_table"], join_condition["right_attribute"], join_condition["left_table"], join_condition["left_attribute"]


def intermediate_join_candidates(left_input, right_input, join_condition, buffer_blocks):
    left_label = input_label(left_input)
    right_label = input_label(right_input)
    candidates = []
    left_outer_cost = estimate_nested_loop_join_cost(
        left_input["rows"], left_input["blocks"], right_input["blocks"], buffer_blocks
    )
    right_outer_cost = estimate_nested_loop_join_cost(
        right_input["rows"],
        right_input["blocks"],
        left_input["blocks"],
        buffer_blocks,
    )
    candidates.append({"algorithm": "NESTED_LOOP_JOIN", "algorithm_cost": min(left_outer_cost, right_outer_cost), "outer": left_label if left_outer_cost <= right_outer_cost else right_label, "inner": right_label if left_outer_cost <= right_outer_cost else left_label})

    if buffer_blocks >= 3:
        left_block_cost = left_input["blocks"] + math.ceil(left_input["blocks"] / (buffer_blocks - 2)) * right_input["blocks"]
        right_block_cost = right_input["blocks"] + math.ceil(right_input["blocks"] / (buffer_blocks - 2)) * left_input["blocks"]
        candidates.append({"algorithm": "BLOCK_NESTED_LOOP_JOIN", "algorithm_cost": min(left_block_cost, right_block_cost), "outer": left_label if left_block_cost <= right_block_cost else right_label, "inner": right_label if left_block_cost <= right_block_cost else left_label})

    if join_condition["operator"] != "=":
        return candidates

    left_table, left_attribute, right_table, right_attribute = orient_join_condition_between_inputs(join_condition, left_input["tables"], right_input["tables"])
    if buffer_blocks >= 3:
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        left_sort_cost = 0 if left_input["sorted_on"] == left_name and left_input["sorted_direction"] == "ASC" else calculate_sort_cost(left_input["blocks"], buffer_blocks)
        right_sort_cost = 0 if right_input["sorted_on"] == right_name and right_input["sorted_direction"] == "ASC" else calculate_sort_cost(right_input["blocks"], buffer_blocks)
        merge_cost = left_sort_cost + right_sort_cost + left_input["blocks"] + right_input["blocks"]
        if not math.isinf(merge_cost):
            candidates.append({"algorithm": "MERGE_JOIN", "algorithm_cost": merge_cost, "left_sort_cost": left_sort_cost, "right_sort_cost": right_sort_cost, "outer": left_label, "inner": right_label})

    hash_details = hash_join_details(left_input["blocks"], right_input["blocks"], buffer_blocks)
    if hash_details is not None:
        candidates.append({"algorithm": "HASH_JOIN", "algorithm_cost": hash_details["cost"], "partitions": hash_details["partitions"], "recursive": hash_details["recursive"], "build": left_label if left_input["blocks"] <= right_input["blocks"] else right_label, "probe": right_label if left_input["blocks"] <= right_input["blocks"] else left_label})
    return candidates


def combine_intermediate_plans(left_input, right_input, join_conditions, buffer_blocks):
    primary_join_condition = join_conditions[0]
    if primary_join_condition["operator"] == "=":
        left_table, left_attribute, right_table, right_attribute = orient_join_condition_between_inputs(primary_join_condition, left_input["tables"], right_input["tables"])
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        result_rows = estimate_join_size(left_input["rows"], right_input["rows"], left_input["distinct_values"][left_name], right_input["distinct_values"][right_name])
    else:
        result_rows = left_input["rows"] * right_input["rows"]

    rows_per_block = max(1, math.floor((left_input["rows_per_block"] * right_input["rows_per_block"]) / (left_input["rows_per_block"] + right_input["rows_per_block"])))
    result_blocks = math.ceil(result_rows / rows_per_block)
    distinct_values = dict(left_input["distinct_values"])
    distinct_values.update(right_input["distinct_values"])
    for name in distinct_values:
        distinct_values[name] = min(distinct_values[name], result_rows)
    if primary_join_condition["operator"] == "=":
        joined_distinct = min(distinct_values[left_name], distinct_values[right_name], result_rows)
        distinct_values[left_name] = joined_distinct
        distinct_values[right_name] = joined_distinct

    combined = []
    for candidate in intermediate_join_candidates(left_input, right_input, primary_join_condition, buffer_blocks):
        operation = dict(candidate)
        operation.update({"operation": "JOIN", "left_tables": sorted(left_input["tables"]), "left_order": left_input["order"], "right_table": "(" + ",".join(right_input["order"]) + ")", "conditions": [primary_join_condition], "materialization_cost": result_blocks, "cost": candidate["algorithm_cost"] + result_blocks, "output_rows": result_rows, "output_blocks": result_blocks})
        sorted_on = left_name if candidate["algorithm"] == "MERGE_JOIN" else None
        sorted_direction = "ASC" if candidate["algorithm"] == "MERGE_JOIN" else None
        combined.append({"tables": left_input["tables"] | right_input["tables"], "order": left_input["order"] + right_input["order"], "rows": result_rows, "blocks": result_blocks, "rows_per_block": rows_per_block, "distinct_values": dict(distinct_values), "sorted_on": sorted_on, "sorted_direction": sorted_direction, "selection_conditions": [], "operations": left_input["operations"] + right_input["operations"] + [operation], "cost": left_input["cost"] + right_input["cost"] + operation["cost"]})
    return combined


def update_distinct_values(left_input, right_input, join_conditions, result_rows, added_table_name):
    distinct_values = dict(left_input["distinct_values"])
    distinct_values.update(right_input["distinct_values"])

    for name in distinct_values:
        distinct_values[name] = min(distinct_values[name], result_rows)

    for join_condition in join_conditions:
        if join_condition["operator"] != "=":
            continue

        left_table, left_attribute, right_table, right_attribute = orient_join_condition(
            join_condition, left_input["tables"], added_table_name
        )
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        joined_distinct = min(
            distinct_values[left_name], distinct_values[right_name], result_rows
        )
        distinct_values[left_name] = joined_distinct
        distinct_values[right_name] = joined_distinct

    return distinct_values


def extend_plan_candidates(
    schema, left_input, right_input, join_conditions, buffer_blocks
):
    added_table_name = next(iter(right_input["tables"]))

    # Postavka ne trazi konjunkciju vise uslova spajanja.
    primary_join_condition = join_conditions[0]
    used_join_conditions = [primary_join_condition]
    result_rows = estimate_result_rows(
        left_input, right_input, used_join_conditions, added_table_name
    )
    rows_per_block = max(
        1,
        math.floor(
            (
                left_input["rows_per_block"]
                * right_input["rows_per_block"]
            )
            /
            (
                left_input["rows_per_block"]
                + right_input["rows_per_block"]
            )
        ),
    )
    result_blocks = math.ceil(result_rows / rows_per_block)

    candidates = join_candidates(
        schema, left_input, right_input, primary_join_condition, buffer_blocks
    )
    left_table, left_attribute, right_table, right_attribute = orient_join_condition(
        primary_join_condition, left_input["tables"], added_table_name
    )
    extended_plans = []

    for candidate in candidates:
        absorbs_inner_selection = candidate.get(
            "absorbs_inner_selection", False
        )
        right_operations = (
            [] if absorbs_inner_selection else right_input["operations"]
        )
        right_cost = 0 if absorbs_inner_selection else right_input["cost"]

        operation = dict(candidate)
        operation.update(
            {
                "operation": "JOIN",
                "left_tables": sorted(left_input["tables"]),
                "left_order": left_input["order"],
                "right_table": added_table_name,
                "conditions": used_join_conditions,
                "materialization_cost": result_blocks,
                "cost": candidate["algorithm_cost"] + result_blocks,
                "output_rows": result_rows,
                "output_blocks": result_blocks,
            }
        )

        sorted_on = None
        sorted_direction = None
        if candidate["algorithm"] == "MERGE_JOIN":
            sorted_on = qualified_name(left_table, left_attribute)
            sorted_direction = "ASC"

        extended_plans.append(
            {
                "tables": left_input["tables"] | right_input["tables"],
                "order": left_input["order"] + [added_table_name],
                "rows": result_rows,
                "blocks": result_blocks,
                "rows_per_block": rows_per_block,
                "distinct_values": update_distinct_values(
                    left_input, right_input, used_join_conditions, result_rows, added_table_name
                ),
                "sorted_on": sorted_on,
                "sorted_direction": sorted_direction,
                "operations": left_input["operations"]
                + right_operations
                + [operation],
                "cost": left_input["cost"]
                + right_cost
                + operation["cost"],
            }
        )

    return extended_plans


def enumerate_complete_join_plans(
    schema, from_tables, selection_conditions, join_conditions
):
    grouped_conditions = {table_name: [] for table_name in from_tables}
    for table_name, conditions in selection_conditions.items():
        grouped_conditions[table_name] = conditions

    base_plans = {
        table_name: build_base_plan(
            schema, table_name, grouped_conditions[table_name]
        )
        for table_name in from_tables
    }

    if len(from_tables) == 1:
        return [copy.deepcopy(base_plans[from_tables[0]])]

    complete_plans = []
    buffer_blocks = schema["bufferBlocks"]
    table_orders = list(permutations(from_tables))

    for order in table_orders:
        current_plans = [copy.deepcopy(base_plans[order[0]])]

        for added_table_name in order[1:]:
            applicable_join_conditions = find_connecting_join_conditions(
                join_conditions, current_plans[0]["tables"], added_table_name
            )
            if not applicable_join_conditions:
                current_plans = []
                break

            next_plans = []
            for current in current_plans:
                next_plans.extend(
                    extend_plan_candidates(
                        schema,
                        current,
                        copy.deepcopy(base_plans[added_table_name]),
                        applicable_join_conditions,
                        buffer_blocks,
                    )
                )
            current_plans = next_plans

        complete_plans.extend(current_plans)

    if len(from_tables) == 4:
        first_table = from_tables[0]
        for partner in from_tables[1:]:
            left_tables = [first_table, partner]
            right_tables = [table_name for table_name in from_tables if table_name not in left_tables]
            connecting_join_conditions = find_join_conditions_between_inputs(join_conditions, set(left_tables), set(right_tables))
            if not connecting_join_conditions:
                continue
            left_pair_conditions = find_join_conditions_between_inputs(
                join_conditions, {left_tables[0]}, {left_tables[1]}
            )
            right_pair_conditions = find_join_conditions_between_inputs(
                join_conditions, {right_tables[0]}, {right_tables[1]}
            )
            if not left_pair_conditions or not right_pair_conditions:
                continue
            left_inputs = enumerate_complete_join_plans(schema, left_tables, {table_name: grouped_conditions[table_name] for table_name in left_tables}, join_conditions)
            right_inputs = enumerate_complete_join_plans(schema, right_tables, {table_name: grouped_conditions[table_name] for table_name in right_tables}, join_conditions)
            for left_input in left_inputs:
                for right_input in right_inputs:
                    complete_plans.extend(combine_intermediate_plans(left_input, right_input, connecting_join_conditions, buffer_blocks))

    if not complete_plans:
        raise ValueError(
            "Nije moguce napraviti plan: tabele nisu povezane JOIN uslovima."
        )

    return complete_plans


def add_order_by_and_projection(plan, query, from_tables, table_attributes, schema):
    result = copy.deepcopy(plan)
    buffer_blocks = schema["bufferBlocks"]

    if query["order_by"]:
        has_previous_operation = bool(result["operations"])
        order_by = query["order_by"]
        order_direction = query["order_by_direction"]
        if "." in order_by:
            order_name = order_by
        else:
            matching_tables = [
                table_name
                for table_name in from_tables
                if order_by in table_attributes[table_name]
            ]
            order_name = qualified_name(matching_tables[0], order_by)

        if (
            result["sorted_on"] == order_name
            and result["sorted_direction"] in [order_direction, "BOTH"]
        ):
            sort_algorithm_cost = (
                result["blocks"] if not has_previous_operation else 0
            )
            sort_materialization_cost = (
                result["blocks"] if not has_previous_operation else 0
            )
            algorithm = "ALREADY_SORTED"
        else:
            sort_algorithm_cost = calculate_sort_cost(
                result["blocks"], buffer_blocks
            )
            if math.isinf(sort_algorithm_cost):
                raise ValueError(
                    "Za spoljno sortiranje potrebna su najmanje 3 bloka bafera."
                )
            sort_materialization_cost = result["blocks"]
            algorithm = "EXTERNAL_MERGE_SORT"

        sort_cost = sort_algorithm_cost + sort_materialization_cost

        result["operations"].append(
            {
                "operation": "ORDER_BY",
                "attribute": order_name,
                "direction": order_direction,
                "algorithm": algorithm,
                "algorithm_cost": sort_algorithm_cost,
                "materialization_cost": sort_materialization_cost,
                "cost": sort_cost,
                "output_rows": result["rows"],
                "output_blocks": result["blocks"],
            }
        )
        result["cost"] += sort_cost
        result["sorted_on"] = order_name
        result["sorted_direction"] = order_direction

    # Projekcija se obavlja dok prethodna operacija proizvodi konacni rezultat.
    # Ako prethodne operacije nema, potrebno je jednom skenirati baznu tabelu.
    projection_algorithm_cost = (
        0 if result["operations"] else result["blocks"]
    )
    projection_materialization_cost = 0
    projection_cost = projection_algorithm_cost
    result["operations"].append(
        {
            "operation": "PROJECTION",
            "attributes": query["select"],
            "algorithm": (
                "ON_THE_FLY_PROJECTION"
                if result["operations"]
                else "LINEAR_SCAN_WITH_PROJECTION"
            ),
            "algorithm_cost": projection_algorithm_cost,
            "materialization_cost": projection_materialization_cost,
            "cost": projection_cost,
            "output_rows": result["rows"],
            "output_blocks": result["blocks"],
        }
    )
    result["cost"] += projection_cost

    return result


def choose_complete_plan(
    schema, query, grouped_selections, join_conditions, table_attributes
):
    join_plans = enumerate_complete_join_plans(
        schema, query["from"], grouped_selections, join_conditions
    )
    complete_plans = [
        add_order_by_and_projection(
            plan, query, query["from"], table_attributes, schema
        )
        for plan in join_plans
    ]
    return min(complete_plans, key=lambda plan: plan["cost"])
