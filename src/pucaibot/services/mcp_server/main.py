import uvicorn
if __name__ == "__main__":
    uvicorn.run("pucaibot.services.mcp_server.app:app", host="0.0.0.0", port=18080)
