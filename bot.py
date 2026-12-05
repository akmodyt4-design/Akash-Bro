import os
import sqlite3
from datetime import datetime, time
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = os.getenv("GUILD_ID")  # Optional: server ID for faster slash-command sync
DB_PATH = os.getenv("DB_PATH", "teams.sqlite3")
IST = ZoneInfo("Asia/Kolkata")
START_HOUR = 17  # 5:00 PM IST
END_HOUR = 24    # Midnight IST

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def in_hours():
    now = datetime.now(IST)
    return START_HOUR <= now.hour < END_HOUR

def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS teams (
                message_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                owner_name TEXT NOT NULL,
                capacity INTEGER NOT NULL,
                members TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            )
        """)

def get_team(message_id):
    with db() as con:
        return con.execute("SELECT * FROM teams WHERE message_id=?", (message_id,)).fetchone()

def all_active_teams():
    with db() as con:
        return con.execute("SELECT * FROM teams WHERE active=1").fetchall()

def member_ids(row):
    raw = row["members"].strip()
    return [int(x) for x in raw.split(",") if x]

def save_members(message_id, ids):
    with db() as con:
        con.execute("UPDATE teams SET members=? WHERE message_id=?",
                    (",".join(map(str, ids)), message_id))

def render_embed(row):
    ids = member_ids(row)
    lines = [f"👑 **Owner:** <@{row['owner_id']}>",
             f"🆔 **Discord ID:** `{row['owner_id']}`",
             "", "**Team members:**"]
    lines.append(f"1. <@{row['owner_id']}> — Owner")
    for n, uid in enumerate(ids, start=2):
        lines.append(f"{n}. <@{uid}> — Joined")
    for n in range(len(ids) + 2, row["capacity"] + 1):
        lines.append(f"{n}. 🟢 **Open slot**")
    status = "TEAM FULL" if len(ids) + 1 >= row["capacity"] else "LOOKING FOR TEAMMATES"
    embed = discord.Embed(
        title=f"🎮 {row['owner_name']}'s Team",
        description="\n".join(lines),
        color=discord.Color.blurple()
    )
    embed.add_field(name="Status", value=status, inline=True)
    embed.add_field(name="Players", value=f"{len(ids)+1}/{row['capacity']}", inline=True)
    embed.set_footer(text="Press Join Team to request a place. One team per player.")
    return embed

class TeamView(discord.ui.View):
    def __init__(self, message_id: int):
        super().__init__(timeout=None)
        self.message_id = message_id
        self.add_item(JoinButton(message_id))
        self.add_item(CloseButton(message_id))

class JoinButton(discord.ui.Button):
    def __init__(self, message_id: int):
        super().__init__(label="Accept / Join Team", style=discord.ButtonStyle.primary,
                         custom_id=f"team_join:{message_id}")
        self.message_id = message_id

    async def callback(self, interaction: discord.Interaction):
        if not in_hours():
            return await interaction.response.send_message(
                "Team registration is available daily from 5:00 PM to 12:00 AM IST.",
                ephemeral=True)
        row = get_team(self.message_id)
        if not row or not row["active"]:
            return await interaction.response.send_message("This team is no longer active.", ephemeral=True)
        uid = interaction.user.id
        if uid == row["owner_id"]:
            return await interaction.response.send_message("You are the owner of this team.", ephemeral=True)
        ids = member_ids(row)
        if uid in ids:
            return await interaction.response.send_message("You have already joined this team.", ephemeral=True)
        if len(ids) + 1 >= row["capacity"]:
            return await interaction.response.send_message("Sorry, this team is full.", ephemeral=True)
        # A player may belong to only one active team.
        for other in all_active_teams():
            if uid == other["owner_id"] or uid in member_ids(other):
                return await interaction.response.send_message(
                    "You are already listed in another active team. Leave that team first.",
                    ephemeral=True)
        ids.append(uid)
        save_members(self.message_id, ids)
        fresh = get_team(self.message_id)
        await interaction.response.edit_message(embed=render_embed(fresh), view=TeamView(self.message_id))
        await interaction.followup.send(f"You joined **{row['owner_name']}**'s team!", ephemeral=True)

class CloseButton(discord.ui.Button):
    def __init__(self, message_id: int):
        super().__init__(label="Close Team", style=discord.ButtonStyle.secondary,
                         custom_id=f"team_close:{message_id}")
        self.message_id = message_id

    async def callback(self, interaction: discord.Interaction):
        row = get_team(self.message_id)
        if not row or not row["active"]:
            return await interaction.response.send_message("This team is already closed.", ephemeral=True)
        if interaction.user.id != row["owner_id"]:
            return await interaction.response.send_message("Only the team owner can close this team.", ephemeral=True)
        with db() as con:
            con.execute("UPDATE teams SET active=0 WHERE message_id=?", (self.message_id,))
        embed = render_embed(row)
        embed.color = discord.Color.dark_grey()
        embed.add_field(name="Status", value="CLOSED", inline=False)
        await interaction.response.edit_message(embed=embed, view=None)

class TeamSetup(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.capacity = 4

    @discord.ui.select(
        placeholder="Choose total team size",
        options=[
            discord.SelectOption(label="2 players", value="2"),
            discord.SelectOption(label="3 players", value="3"),
            discord.SelectOption(label="4 players", value="4", default=True),
        ],
        min_values=1, max_values=1
    )
    async def choose_size(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.capacity = int(select.values[0])
        await interaction.response.send_message(
            f"Team size set to **{self.capacity} players**. Press Create Team.",
            ephemeral=True)

    @discord.ui.button(label="Create Team", style=discord.ButtonStyle.success)
    async def create_team(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not in_hours():
            return await interaction.response.send_message(
                "Team registration is available daily from 5:00 PM to 12:00 AM IST.",
                ephemeral=True)
        uid = interaction.user.id
        for row in all_active_teams():
            if uid == row["owner_id"] or uid in member_ids(row):
                return await interaction.response.send_message(
                    "You already have an active team or are in another team.",
                    ephemeral=True)
        channel = interaction.channel
        if channel is None or interaction.guild is None:
            return await interaction.response.send_message("Use this command inside your server channel.", ephemeral=True)
        placeholder = discord.Embed(title="Creating team…", description="Please wait.")
        await interaction.response.send_message("Your team card is being created in this channel.", ephemeral=True)
        message = await channel.send(embed=placeholder)
        with db() as con:
            con.execute(
                "INSERT INTO teams(message_id,channel_id,guild_id,owner_id,owner_name,capacity,members,active) VALUES(?,?,?,?,?,?,?,1)",
                (message.id, channel.id, interaction.guild.id, uid, interaction.user.display_name,
                 self.capacity, "",))
        row = get_team(message.id)
        await message.edit(embed=render_embed(row), view=TeamView(message.id))

@bot.event
async def on_ready():
    init_db()
    for row in all_active_teams():
        bot.add_view(TeamView(row["message_id"]))
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
    else:
        await bot.tree.sync()
    print(f"Logged in as {bot.user}. Team bot is ready.")

@bot.tree.command(name="need-team", description="Create a team card and invite players to join.")
async def need_team(interaction: discord.Interaction):
    if not in_hours():
        return await interaction.response.send_message(
            "Team registration is available daily from 5:00 PM to 12:00 AM IST.",
            ephemeral=True)
    await interaction.response.send_message(
        "Choose how many players your team can have, then press Create Team.",
        view=TeamSetup(), ephemeral=True)

@bot.tree.command(name="team-help", description="Show how the team registration system works.")
async def team_help(interaction: discord.Interaction):
    await interaction.response.send_message(
        "**Looking for a Team**\n"
        "• Use `/need-team` between 5 PM and midnight IST.\n"
        "• Choose a team size (2, 3, or 4) and create your card.\n"
        "• Other players press **Accept / Join Team**.\n"
        "• The card updates automatically and shows open slots.\n"
        "• The owner can press **Close Team**.\n"
        "• A player can be in only one active team at a time.",
        ephemeral=True)

if not TOKEN:
    raise RuntimeError("Set DISCORD_TOKEN in your environment variables.")
bot.run(TOKEN)
