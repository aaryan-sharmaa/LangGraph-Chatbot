from dotenv import load_dotenv
from langchain_core.tools import tool
from langchain_tavily import TavilySearch

load_dotenv()


@tool
def calculator(a: float, b: float, operation: str) -> str:
    """Perform arithmetic on two numbers.

    Supported operations:
    add, subtract, multiply, divide.
    """

    operation = operation.lower().strip()

    if operation in ["add", "addition", "plus", "+"]:
        result = a + b
    elif operation in ["subtract", "subtraction", "minus", "-"]:
        result = a - b
    elif operation in ["multiply", "multiplication", "times", "*"]:
        result = a * b
    elif operation in ["divide", "division", "/"]:
        if b == 0:
            return "Cannot divide by zero."
        result = a / b
    else:
        return f"Invalid operation: {operation}"

    return str(result)


web_search = TavilySearch(max_results=3)

tools = [calculator, web_search]