# Snowglobe

A personal agent on [Fly.io Sprites](https://fly.io/sprites) that anyone on the internet can email. It is built so that no message can take it over.

Built for Fly.io's Hack-mas 2026. **Work in progress.**

## The idea

A useful personal agent has three things: private data, mail from strangers, and a way to send data out. Put all three in one place, and a single well-crafted email can make it leak.

Snowglobe splits the agent across Sprites so that no Sprite holds all three:

- **Reader:** reads one stranger's message in a throwaway Sprite with no keys and no private data, and returns a small typed record.
- **Planner:** sees the owner's goals and those typed records, never the raw text, and proposes actions.
- **Gate:** plain code with no LLM. It checks every proposed action against a fixed policy before anything happens.

Fly enforces the split itself, through connectors, egress policies and service grants, instead of a prompt asking the model to be careful.

## Status

Day 1: setting up and testing the Sprites features the design relies on. See [spikes/](spikes/).

## License

MIT
