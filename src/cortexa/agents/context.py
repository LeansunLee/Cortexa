from cortexa.agents.prompts import reference_message


async def organization_reference(agent, db):
    # Proxy context is not forwarded: external requests retain their configured payload allowlist.
    if getattr(agent, "agent_type", "llm") == "proxy":
        return []
    from cortexa.organization.service import organization_context
    return [reference_message("当前空间组织与真人职责", await organization_context(db, agent.workspace_id))]
