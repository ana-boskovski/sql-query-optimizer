import json
# ugradjena biblioteka, pretvara json format u python dictionary

def load_schema(path):
    with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)

    return data