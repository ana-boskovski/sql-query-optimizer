import copy
import itertools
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


def plan_label(plan):
    if len(plan["tables"]) == 1:
        table_name = next(iter(plan["tables"]))
        if plan.get("selection_conditions"):
            return table_name + " (nakon selekcije)"
        return table_name

    return "medjurezultat[" + " JOIN ".join(plan["order"]) + "]"


def build_base_plan(schema, table_name, conditions):
    table_data = get_table_data(schema, table_name)

    if conditions:
        rows, blocks, selectivity = estimate_combined_selection(
            table_data, conditions
        )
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
        "rows_per_block": table_data["rowsPerBlock"],
        "distinct_values": initial_distinct_values(
            table_data, rows, conditions
        ),
        "sorted_on": sorted_on,
        "sorted_direction": sorted_direction,
        "selection_conditions": conditions,
        "operations": operations,
        "cost": operation_cost,
    }


def find_connecting_edges(join_edges, joined_tables, new_table):
    connecting = []

    for edge in join_edges:
        if edge["left_table"] in joined_tables and edge["right_table"] == new_table:
            connecting.append(edge)
        elif edge["right_table"] in joined_tables and edge["left_table"] == new_table:
            connecting.append(edge)

    return connecting


def orient_edge(edge, joined_tables, new_table):
    if edge["left_table"] in joined_tables and edge["right_table"] == new_table:
        return (
            edge["left_table"],
            edge["left_attribute"],
            edge["right_table"],
            edge["right_attribute"],
        )

    return (
        edge["right_table"],
        edge["right_attribute"],
        edge["left_table"],
        edge["left_attribute"],
    )


def estimate_result_rows(left_plan, right_plan, connecting_edges, new_table):
    edge = connecting_edges[0]

    if edge["operator"] == "=":
        left_table, left_attribute, right_table, right_attribute = orient_edge(
            edge, left_plan["tables"], new_table
        )
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        return estimate_join_size(
            left_plan["rows"],
            right_plan["rows"],
            left_plan["distinct_values"][left_name],
            right_plan["distinct_values"][right_name],
        )

    # Prezentacije ne daju formulu za velicinu nejednakosnog spoja.
    # Zato koristimo sigurnu gornju granicu: kartezijanski proizvod.
    return left_plan["rows"] * right_plan["rows"]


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
    schema, left_plan, right_plan, edge, new_table, buffer_blocks
):
    left_table, left_attribute, right_table, right_attribute = orient_edge(
        edge, left_plan["tables"], new_table
    )
    candidates = []
    left_label = plan_label(left_plan)
    right_label = plan_label(right_plan)

    left_outer_cost = estimate_nested_loop_join_cost(
        left_plan["rows"], left_plan["blocks"], right_plan["blocks"]
    )
    right_outer_cost = estimate_nested_loop_join_cost(
        right_plan["rows"], right_plan["blocks"], left_plan["blocks"]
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
        left_block_cost = left_plan["blocks"] + math.ceil(
            left_plan["blocks"] / (buffer_blocks - 2)
        ) * right_plan["blocks"]
        right_block_cost = right_plan["blocks"] + math.ceil(
            right_plan["blocks"] / (buffer_blocks - 2)
        ) * left_plan["blocks"]
        candidates.append(
            {
                "algorithm": "BLOCK_NESTED_LOOP_JOIN",
                "algorithm_cost": min(left_block_cost, right_block_cost),
                "outer": left_label if left_block_cost <= right_block_cost else right_label,
                "inner": right_label if left_block_cost <= right_block_cost else left_label,
            }
        )

    if edge["operator"] == "=":
        right_table_data = get_table_data(schema, right_table)
        right_attribute_data = get_attribute_data(right_table_data, right_attribute)
        indexes = find_join_indexes(
            right_table_data,
            right_attribute,
            right_plan["selection_conditions"],
        )

        for index, index_attributes in indexes:
            lookup_cost = estimate_join_index_lookup_cost(
                right_table_data,
                right_attribute_data,
                index,
                index_attributes,
            )
            cost = estimate_index_nested_loop_cost(
                left_plan["rows"], left_plan["blocks"], lookup_cost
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
                        right_plan["selection_conditions"]
                    ),
                    "inner_selection_conditions": right_plan[
                        "selection_conditions"
                    ],
                }
            )

        if buffer_blocks >= 3:
            left_name = qualified_name(left_table, left_attribute)
            right_name = qualified_name(right_table, right_attribute)
            left_is_sorted = (
                left_plan["sorted_on"] == left_name
                and left_plan["sorted_direction"] == "ASC"
            )
            right_is_sorted = (
                right_plan["sorted_on"] == right_name
                and right_plan["sorted_direction"] == "ASC"
            )
            left_sort_cost = (
                0
                if left_is_sorted
                else calculate_sort_cost(
                    left_plan["blocks"], buffer_blocks
                )
            )
            right_sort_cost = (
                0
                if right_is_sorted
                else calculate_sort_cost(
                    right_plan["blocks"], buffer_blocks
                )
            )
            merge_cost = (
                left_sort_cost
                + right_sort_cost
                + left_plan["blocks"]
                + right_plan["blocks"]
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
            left_plan["blocks"], right_plan["blocks"], buffer_blocks
        )
        if hash_details is not None:
            candidates.append(
                {
                    "algorithm": "HASH_JOIN",
                    "algorithm_cost": hash_details["cost"],
                    "partitions": hash_details["partitions"],
                    "recursive": hash_details["recursive"],
                    "build": left_label
                    if left_plan["blocks"] <= right_plan["blocks"]
                    else right_label,
                    "probe": right_label
                    if left_plan["blocks"] <= right_plan["blocks"]
                    else left_label,
                }
            )

    return candidates



def find_edges_between_plans(join_edges, left_tables, right_tables):
    return [edge for edge in join_edges if (edge["left_table"] in left_tables and edge["right_table"] in right_tables) or (edge["right_table"] in left_tables and edge["left_table"] in right_tables)]


def orient_edge_between_plans(edge, left_tables, right_tables):
    if edge["left_table"] in left_tables and edge["right_table"] in right_tables:
        return edge["left_table"], edge["left_attribute"], edge["right_table"], edge["right_attribute"]
    return edge["right_table"], edge["right_attribute"], edge["left_table"], edge["left_attribute"]


def intermediate_join_candidates(left_plan, right_plan, edge, buffer_blocks):
    left_label = plan_label(left_plan)
    right_label = plan_label(right_plan)
    candidates = []
    left_outer_cost = estimate_nested_loop_join_cost(left_plan["rows"], left_plan["blocks"], right_plan["blocks"])
    right_outer_cost = estimate_nested_loop_join_cost(right_plan["rows"], right_plan["blocks"], left_plan["blocks"])
    candidates.append({"algorithm": "NESTED_LOOP_JOIN", "algorithm_cost": min(left_outer_cost, right_outer_cost), "outer": left_label if left_outer_cost <= right_outer_cost else right_label, "inner": right_label if left_outer_cost <= right_outer_cost else left_label})

    if buffer_blocks >= 3:
        left_block_cost = left_plan["blocks"] + math.ceil(left_plan["blocks"] / (buffer_blocks - 2)) * right_plan["blocks"]
        right_block_cost = right_plan["blocks"] + math.ceil(right_plan["blocks"] / (buffer_blocks - 2)) * left_plan["blocks"]
        candidates.append({"algorithm": "BLOCK_NESTED_LOOP_JOIN", "algorithm_cost": min(left_block_cost, right_block_cost), "outer": left_label if left_block_cost <= right_block_cost else right_label, "inner": right_label if left_block_cost <= right_block_cost else left_label})

    if edge["operator"] != "=":
        return candidates

    left_table, left_attribute, right_table, right_attribute = orient_edge_between_plans(edge, left_plan["tables"], right_plan["tables"])
    if buffer_blocks >= 3:
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        left_sort_cost = 0 if left_plan["sorted_on"] == left_name and left_plan["sorted_direction"] == "ASC" else calculate_sort_cost(left_plan["blocks"], buffer_blocks)
        right_sort_cost = 0 if right_plan["sorted_on"] == right_name and right_plan["sorted_direction"] == "ASC" else calculate_sort_cost(right_plan["blocks"], buffer_blocks)
        merge_cost = left_sort_cost + right_sort_cost + left_plan["blocks"] + right_plan["blocks"]
        if not math.isinf(merge_cost):
            candidates.append({"algorithm": "MERGE_JOIN", "algorithm_cost": merge_cost, "left_sort_cost": left_sort_cost, "right_sort_cost": right_sort_cost, "outer": left_label, "inner": right_label})

    hash_details = hash_join_details(left_plan["blocks"], right_plan["blocks"], buffer_blocks)
    if hash_details is not None:
        candidates.append({"algorithm": "HASH_JOIN", "algorithm_cost": hash_details["cost"], "partitions": hash_details["partitions"], "recursive": hash_details["recursive"], "build": left_label if left_plan["blocks"] <= right_plan["blocks"] else right_label, "probe": right_label if left_plan["blocks"] <= right_plan["blocks"] else left_label})
    return candidates


def combine_intermediate_plans(left_plan, right_plan, edges, buffer_blocks):
    primary_edge = edges[0]
    if primary_edge["operator"] == "=":
        left_table, left_attribute, right_table, right_attribute = orient_edge_between_plans(primary_edge, left_plan["tables"], right_plan["tables"])
        left_name = qualified_name(left_table, left_attribute)
        right_name = qualified_name(right_table, right_attribute)
        result_rows = estimate_join_size(left_plan["rows"], right_plan["rows"], left_plan["distinct_values"][left_name], right_plan["distinct_values"][right_name])
    else:
        result_rows = left_plan["rows"] * right_plan["rows"]

    rows_per_block = max(1, math.floor((left_plan["rows_per_block"] * right_plan["rows_per_block"]) / (left_plan["rows_per_block"] + right_plan["rows_per_block"])))
    result_blocks = math.ceil(result_rows / rows_per_block)
    distinct_values = dict(left_plan["distinct_values"])
    distinct_values.update(right_plan["distinct_values"])
    for name in distinct_values:
        distinct_values[name] = min(distinct_values[name], result_rows)
    if primary_edge["operator"] == "=":
        joined_distinct = min(distinct_values[left_name], distinct_values[right_name], result_rows)
        distinct_values[left_name] = joined_distinct
        distinct_values[right_name] = joined_distinct

    combined = []
    for candidate in intermediate_join_candidates(left_plan, right_plan, primary_edge, buffer_blocks):
        operation = dict(candidate)
        operation.update({"operation": "JOIN", "left_tables": sorted(left_plan["tables"]), "left_order": left_plan["order"], "right_table": "(" + ",".join(right_plan["order"]) + ")", "conditions": [primary_edge], "materialization_cost": result_blocks, "cost": candidate["algorithm_cost"] + result_blocks, "output_rows": result_rows, "output_blocks": result_blocks})
        sorted_on = left_name if candidate["algorithm"] == "MERGE_JOIN" else None
        sorted_direction = "ASC" if candidate["algorithm"] == "MERGE_JOIN" else None
        combined.append({"tables": left_plan["tables"] | right_plan["tables"], "order": left_plan["order"] + right_plan["order"], "rows": result_rows, "blocks": result_blocks, "rows_per_block": rows_per_block, "distinct_values": dict(distinct_values), "sorted_on": sorted_on, "sorted_direction": sorted_direction, "selection_conditions": [], "operations": left_plan["operations"] + right_plan["operations"] + [operation], "cost": left_plan["cost"] + right_plan["cost"] + operation["cost"]})
    return combined


def update_distinct_values(left_plan, right_plan, edges, result_rows, new_table):
    distinct_values = dict(left_plan["distinct_values"])
    distinct_values.update(right_plan["distinct_values"])

    for name in distinct_values:
        distinct_values[name] = min(distinct_values[name], result_rows)

    for edge in edges:
        if edge["operator"] != "=":
            continue

        left_table, left_attribute, right_table, right_attribute = orient_edge(
            edge, left_plan["tables"], new_table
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
    schema, left_plan, right_plan, edges, new_table, buffer_blocks
):
    # Postavka ne trazi konjunkciju vise uslova spajanja.
    primary_edge = edges[0]
    used_edges = [primary_edge]
    result_rows = estimate_result_rows(
        left_plan, right_plan, used_edges, new_table
    )
    rows_per_block = max(
        1,
        math.floor(
            (
                left_plan["rows_per_block"]
                * right_plan["rows_per_block"]
            )
            /
            (
                left_plan["rows_per_block"]
                + right_plan["rows_per_block"]
            )
        ),
    )
    result_blocks = math.ceil(result_rows / rows_per_block)

    candidates = join_candidates(
        schema, left_plan, right_plan, primary_edge, new_table, buffer_blocks
    )
    left_table, left_attribute, right_table, right_attribute = orient_edge(
        primary_edge, left_plan["tables"], new_table
    )
    extended_plans = []

    for candidate in candidates:
        absorbs_inner_selection = candidate.get(
            "absorbs_inner_selection", False
        )
        right_operations = (
            [] if absorbs_inner_selection else right_plan["operations"]
        )
        right_cost = 0 if absorbs_inner_selection else right_plan["cost"]

        operation = dict(candidate)
        operation.update(
            {
                "operation": "JOIN",
                "left_tables": sorted(left_plan["tables"]),
                "left_order": left_plan["order"],
                "right_table": new_table,
                "conditions": used_edges,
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
                "tables": left_plan["tables"] | right_plan["tables"],
                "order": left_plan["order"] + [new_table],
                "rows": result_rows,
                "blocks": result_blocks,
                "rows_per_block": rows_per_block,
                "distinct_values": update_distinct_values(
                    left_plan, right_plan, used_edges, result_rows, new_table
                ),
                "sorted_on": sorted_on,
                "sorted_direction": sorted_direction,
                "operations": left_plan["operations"]
                + right_operations
                + [operation],
                "cost": left_plan["cost"]
                + right_cost
                + operation["cost"],
            }
        )

    return extended_plans


def enumerate_complete_join_plans(
    schema, from_tables, selection_conditions, join_edges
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

    for order in itertools.permutations(from_tables):
        current_plans = [copy.deepcopy(base_plans[order[0]])]

        for new_table in order[1:]:
            edges = find_connecting_edges(
                join_edges, current_plans[0]["tables"], new_table
            )
            if not edges:
                # Vise tabela bez uslova spajanja predstavlja kartezijanski proizvod.
                edges = [
                    {
                        "left_table": sorted(current_plans[0]["tables"])[0],
                        "left_attribute": None,
                        "right_table": new_table,
                        "right_attribute": None,
                        "operator": "CROSS",
                    }
                ]

            next_plans = []
            for current in current_plans:
                next_plans.extend(
                    extend_plan_candidates(
                        schema,
                        current,
                        copy.deepcopy(base_plans[new_table]),
                        edges,
                        new_table,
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
            connecting_edges = find_edges_between_plans(join_edges, set(left_tables), set(right_tables))
            if not connecting_edges:
                continue
            left_plans = enumerate_complete_join_plans(schema, left_tables, {table_name: grouped_conditions[table_name] for table_name in left_tables}, join_edges)
            right_plans = enumerate_complete_join_plans(schema, right_tables, {table_name: grouped_conditions[table_name] for table_name in right_tables}, join_edges)
            for left_plan in left_plans:
                for right_plan in right_plans:
                    complete_plans.extend(combine_intermediate_plans(left_plan, right_plan, connecting_edges, buffer_blocks))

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
    schema, query, grouped_selections, join_edges, table_attributes
):
    join_plans = enumerate_complete_join_plans(
        schema, query["from"], grouped_selections, join_edges
    )
    complete_plans = [
        add_order_by_and_projection(
            plan, query, query["from"], table_attributes, schema
        )
        for plan in join_plans
    ]
    return min(complete_plans, key=lambda plan: plan["cost"])
