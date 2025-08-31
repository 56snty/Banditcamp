import discord
from discord.ext import commands, tasks
from discord import app_commands
import aiohttp
import asyncio
import re
from datetime import datetime, timedelta
import os
import json
import sqlite3
from bs4 import BeautifulSoup
import logging
from typing import Dict, List, Set, Optional

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("bandit_bot.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('LowkeyBanditBot')

# Custom bot class for additional functionality
class LowkeyBanditBot(commands.Bot):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ready = False
        self.session = None
        self.db_path = "bandit_data.db"
        self.init_db()
        
    def init_db(self):
        """Initialize the SQLite database"""
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        
        # Create tables if they don't exist
        c.execute('''
            CREATE TABLE IF NOT EXISTS promotion_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE,
                source TEXT,
                found_date TIMESTAMP,
                posted BOOLEAN DEFAULT FALSE
            )
        ''')
        
        c.execute('''
            CREATE TABLE IF NOT EXISTS battle_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                link TEXT UNIQUE,
                source TEXT,
                found_date TIMESTAMP,
                posted BOOLEAN DEFAULT FALSE
            )
        ''')
        
        c.execute('''
            CREATE TABLE IF NOT EXISTS config (
                guild_id INTEGER PRIMARY KEY,
                alert_channel_id INTEGER,
                last_checked_twitter TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        conn.commit()
        conn.close()
        logger.info("Database initialized")

    async def setup_hook(self):
        """Async setup when bot starts"""
        self.session = aiohttp.ClientSession()
        # Start background tasks
        self.check_discord_channels.start()
        self.check_twitter.start()
        self.cleanup_old_data.start()

    async def close(self):
        """Cleanup when bot shuts down"""
        if self.session:
            await self.session.close()
        await super().close()

    async def on_ready(self):
        if not self.ready:
            self.ready = True
            logger.info(f'{self.user} is now online!')
            logger.info(f'Logged in as {self.user.name} - {self.user.id}')
            
            # Sync application commands
            try:
                synced = await self.tree.sync()
                logger.info(f"Synced {len(synced)} command(s)")
            except Exception as e:
                logger.error(f"Failed to sync commands: {e}")

# Initialize bot with custom class
intents = discord.Intents.default()
intents.message_content = True
bot = LowkeyBanditBot(
    command_prefix='!',
    intents=intents,
    activity=discord.Activity(
        type=discord.ActivityType.watching, 
        name="for Bandit codes 👀"
    ),
    status=discord.Status.online
)

# Configuration
DISCORD_CHANNEL_IDS = [863745817361252362, 845660610414641182]
TWITTER_URL = "https://x.com/bandit"
CHECK_INTERVAL = 300  # 5 minutes
TWITTER_CHECK_INTERVAL = 600  # 10 minutes
DATA_CLEANUP_INTERVAL = 86400  # 24 hours

# Custom colors for embeds
class Colors:
    PRIMARY = 0x00FF8C  # Bright green
    SUCCESS = 0x00CC66  # Green
    WARNING = 0xFFAA00  # Orange
    ERROR = 0xFF3333   # Red
    INFO = 0x00BFFF    # Blue

# Utility functions
def get_db_connection():
    return sqlite3.connect(bot.db_path)

def add_promotion_code(code: str, source: str):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "INSERT OR IGNORE INTO promotion_codes (code, source, found_date) VALUES (?, ?, ?)",
            (code, source, datetime.now())
        )
        conn.commit()
        return c.lastrowid
    except sqlite3.Error as e:
        logger.error(f"Database error adding promotion code: {e}")
        return None
    finally:
        conn.close()

def add_battle_link(link: str, source: str):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "INSERT OR IGNORE INTO battle_links (link, source, found_date) VALUES (?, ?, ?)",
            (link, source, datetime.now())
        )
        conn.commit()
        return c.lastrowid
    except sqlite3.Error as e:
        logger.error(f"Database error adding battle link: {e}")
        return None
    finally:
        conn.close()

def get_unposted_codes() -> List[tuple]:
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "SELECT id, code, source FROM promotion_codes WHERE posted = FALSE"
        )
        return c.fetchall()
    except sqlite3.Error as e:
        logger.error(f"Database error getting unposted codes: {e}")
        return []
    finally:
        conn.close()

def get_unposted_links() -> List[tuple]:
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "SELECT id, link, source FROM battle_links WHERE posted = FALSE"
        )
        return c.fetchall()
    finally:
        conn.close()

def mark_code_posted(code_id: int):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "UPDATE promotion_codes SET posted = TRUE WHERE id = ?",
            (code_id,)
        )
        conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Database error marking code as posted: {e}")
    finally:
        conn.close()

def mark_link_posted(link_id: int):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "UPDATE battle_links SET posted = TRUE WHERE id = ?",
            (link_id,)
        )
        conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Database error marking link as posted: {e}")
    finally:
        conn.close()

def get_alert_channel(guild_id: int) -> Optional[int]:
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "SELECT alert_channel_id FROM config WHERE guild_id = ?",
            (guild_id,)
        )
        result = c.fetchone()
        return result[0] if result else None
    except sqlite3.Error as e:
        logger.error(f"Database error getting alert channel: {e}")
        return None
    finally:
        conn.close()

def set_alert_channel(guild_id: int, channel_id: int):
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "INSERT OR REPLACE INTO config (guild_id, alert_channel_id) VALUES (?, ?)",
            (guild_id, channel_id)
        )
        conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Database error setting alert channel: {e}")
    finally:
        conn.close()

def get_last_twitter_check() -> datetime:
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute("SELECT last_checked_twitter FROM config LIMIT 1")
        result = c.fetchone()
        if result:
            return datetime.fromisoformat(result[0])
        return datetime.now() - timedelta(hours=1)
    except sqlite3.Error as e:
        logger.error(f"Database error getting last Twitter check: {e}")
        return datetime.now() - timedelta(hours=1)
    finally:
        conn.close()

def set_last_twitter_check():
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute(
            "UPDATE config SET last_checked_twitter = ? WHERE rowid = 1",
            (datetime.now(),)
        )
        conn.commit()
    except sqlite3.Error as e:
        logger.error(f"Database error setting last Twitter check: {e}")
    finally:
        conn.close()

# Create a custom embed style
def create_embed(title: str, description: str, color: int, fields: List[Dict] = None) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now()
    )
    embed.set_footer(text="Lowkey Bandit Bot • Made with ❤️ by Lowkey", icon_url="https://i.imgur.com/3Q3ZQ9q.png")
    
    if fields:
        for field in fields:
            embed.add_field(
                name=field.get("name", ""),
                value=field.get("value", ""),
                inline=field.get("inline", False)
            )
    
    return embed

# Background tasks
@tasks.loop(seconds=CHECK_INTERVAL)
async def check_discord_channels():
    """Check Discord channels for new promotion codes"""
    logger.info("Checking Discord channels for new codes...")
    
    for channel_id in DISCORD_CHANNEL_IDS:
        channel = bot.get_channel(channel_id)
        if not channel:
            logger.warning(f"Could not find channel with ID {channel_id}")
            continue
            
        try:
            async for message in channel.history(limit=100):
                # Check for promotion codes
                codes = re.findall(r'\b[a-f0-9]{10}\b', message.content.lower())
                for code in codes:
                    if add_promotion_code(code, f"Discord: {channel.name}"):
                        logger.info(f"New promotion code found in Discord: {code}")
                
                # Check for funded battle links
                battle_links = re.findall(r'https?://bandit\.camp/crate-battles/[^\s]+', message.content)
                for link in battle_links:
                    if add_battle_link(link, f"Discord: {channel.name}"):
                        logger.info(f"New funded battle link: {link}")
                        
        except discord.Forbidden:
            logger.error(f"Don't have permission to read messages in channel {channel_id}")
        except discord.HTTPException as e:
            logger.error(f"Error retrieving messages from channel {channel_id}: {e}")

@tasks.loop(seconds=TWITTER_CHECK_INTERVAL)
async def check_twitter():
    """Check Twitter for new promotion codes"""
    logger.info("Checking Twitter for new codes...")
    
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        }
        
        async with bot.session.get(TWITTER_URL, headers=headers) as response:
            if response.status == 200:
                html = await response.text()
                
                # Look for promotion codes in the page content
                codes = re.findall(r'\b[a-f0-9]{10}\b', html.lower())
                for code in codes:
                    if add_promotion_code(code, "Twitter"):
                        logger.info(f"New promotion code found on Twitter: {code}")
                
                # Look for battle links
                battle_links = re.findall(r'https?://bandit\.camp/crate-battles/[^\s"\']+', html)
                for link in battle_links:
                    if add_battle_link(link, "Twitter"):
                        logger.info(f"New funded battle link from Twitter: {link}")
                
                set_last_twitter_check()
            else:
                logger.warning(f"Twitter returned status code: {response.status}")
                
    except Exception as e:
        logger.error(f"Error checking Twitter: {e}")

@tasks.loop(seconds=30)
async def post_new_items():
    """Post new codes and links to the alert channel"""
    # Get all guilds the bot is in
    for guild in bot.guilds:
        alert_channel_id = get_alert_channel(guild.id)
        if not alert_channel_id:
            continue
            
        channel = guild.get_channel(alert_channel_id)
        if not channel:
            continue
            
        # Post new promotion codes
        unposted_codes = get_unposted_codes()
        for code_id, code, source in unposted_codes:
            embed = create_embed(
                "🎉 New Promotion Code Found!",
                f"A new Bandit promotion code has been discovered!",
                Colors.SUCCESS,
                fields=[
                    {"name": "Code", "value": f"`{code}`", "inline": True},
                    {"name": "Source", "value": source, "inline": True},
                    {"name": "How to Use", "value": "Enter this code in the Bandit Camp game to redeem your rewards!", "inline": False}
                ]
            )
            
            try:
                await channel.send(embed=embed)
                mark_code_posted(code_id)
                logger.info(f"Posted new promotion code: {code}")
            except discord.HTTPException as e:
                logger.error(f"Failed to post promotion code: {e}")
        
        # Post new battle links
        unposted_links = get_unposted_links()
        for link_id, link, source in unposted_links:
            embed = create_embed(
                "⚔️ New Funded Battle Link!",
                f"A new funded battle has been posted!",
                Colors.INFO,
                fields=[
                    {"name": "Link", "value": f"[Click here to join]({link})", "inline": False},
                    {"name": "Source", "value": source, "inline": True}
                ]
            )
            
            try:
                await channel.send(embed=embed)
                mark_link_posted(link_id)
                logger.info(f"Posted new battle link: {link}")
            except discord.HTTPException as e:
                logger.error(f"Failed to post battle link: {e}")

@tasks.loop(hours=24)
async def cleanup_old_data():
    """Clean up old data from the database"""
    logger.info("Cleaning up old data...")
    
    conn = get_db_connection()
    c = conn.cursor()
    
    # Delete codes older than 30 days
    c.execute(
        "DELETE FROM promotion_codes WHERE found_date < ?",
        (datetime.now() - timedelta(days=30),)
    )
    
    # Delete links older than 30 days
    c.execute(
        "DELETE FROM battle_links WHERE found_date < ?",
        (datetime.now() - timedelta(days=30),)
    )
    
    conn.commit()
    conn.close()
    
    logger.info("Old data cleanup completed")

# Bot events
@bot.event
async def on_guild_join(guild):
    """When the bot joins a new guild"""
    # Find the first text channel where the bot can send messages
    for channel in guild.text_channels:
        if channel.permissions_for(guild.me).send_messages:
            embed = create_embed(
                "Thanks for adding Lowkey's Bandit Bot!",
                "I'll automatically monitor Bandit Camp's Discord and Twitter for promotion codes and funded battles.\n\n"
                "**To get started:**\n"
                "1. Use `/setchannel` to set where I should post alerts\n"
                "2. I'll automatically start monitoring for codes\n"
                "3. Use `/codes` to see all found codes\n\n"
                "I was created by **Lowkey** to help the Bandit Camp community!",
                Colors.PRIMARY
            )
            
            try:
                await channel.send(embed=embed)
                set_alert_channel(guild.id, channel.id)
                break
            except discord.HTTPException:
                continue

# Application commands (slash commands)
@bot.tree.command(name="setchannel", description="Set the channel where code alerts will be posted")
@app_commands.describe(channel="The channel to send alerts to")
async def setchannel(interaction: discord.Interaction, channel: discord.TextChannel):
    """Set the alert channel for code notifications"""
    if not interaction.user.guild_permissions.manage_guild:
        embed = create_embed(
            "Permission Denied",
            "You need the 'Manage Server' permission to use this command.",
            Colors.ERROR
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return
    
    set_alert_channel(interaction.guild_id, channel.id)
    
    embed = create_embed(
        "Channel Set Successfully",
        f"Code alerts will now be posted in {channel.mention}",
        Colors.SUCCESS
    )
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="codes", description="Show all found promotion codes")
async def codes(interaction: discord.Interaction):
    """Show all found promotion codes"""
    conn = get_db_connection()
    c = conn.cursor()
    
    c.execute(
        "SELECT code, source, found_date FROM promotion_codes ORDER BY found_date DESC LIMIT 20"
    )
    codes = c.fetchall()
    conn.close()
    
    if not codes:
        embed = create_embed(
            "No Codes Found",
            "I haven't found any promotion codes yet. Check back later!",
            Colors.INFO
        )
        await interaction.response.send_message(embed=embed)
        return
    
    code_list = []
    for code, source, found_date in codes:
        code_list.append(f"• `{code}` - {source} ({found_date[:10]})")
    
    embed = create_embed(
        "📋 Recently Found Promotion Codes",
        "\n".join(code_list),
        Colors.PRIMARY,
        fields=[
            {"name": "Total Codes Found", "value": str(len(codes)), "inline": True},
            {"name": "How to Use", "value": "Enter these codes in the Bandit Camp game to redeem rewards!", "inline": True}
        ]
    )
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="stats", description="Show bot statistics")
async def stats(interaction: discord.Interaction):
    """Show bot statistics"""
    conn = get_db_connection()
    c = conn.cursor()
    
    # Get total codes
    c.execute("SELECT COUNT(*) FROM promotion_codes")
    total_codes = c.fetchone()[0]
    
    # Get total links
    c.execute("SELECT COUNT(*) FROM battle_links")
    total_links = c.fetchone()[0]
    
    # Get recent codes (last 7 days)
    c.execute(
        "SELECT COUNT(*) FROM promotion_codes WHERE found_date > ?",
        (datetime.now() - timedelta(days=7),)
    )
    recent_codes = c.fetchone()[0]
    
    conn.close()
    
    embed = create_embed(
        "📊 Bandit Bot Statistics",
        "Here's what I've found so far:",
        Colors.INFO,
        fields=[
            {"name": "Total Promotion Codes", "value": str(total_codes), "inline": True},
            {"name": "Total Battle Links", "value": str(total_links), "inline": True},
            {"name": "Codes This Week", "value": str(recent_codes), "inline": True},
            {"name": "Monitoring", "value": f"• {len(DISCORD_CHANNEL_IDS)} Discord channels\n• Twitter: @bandit", "inline": False},
            {"name": "Uptime", "value": f"<t:{int(bot.start_time.timestamp())}:R>", "inline": True}
        ]
    )
    
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="invite", description="Get an invite link for the bot")
async def invite(interaction: discord.Interaction):
    """Get an invite link for the bot"""
    embed = create_embed(
        "Invite Lowkey's Bandit Bot",
        "Want to add this bot to your own server? Use the link below!",
        Colors.PRIMARY,
        fields=[
            {"name": "Invite Link", "value": "[Click here to invite](https://discord.com/oauth2/authorize?client_id=YOUR_BOT_ID&permissions=274878294080&scope=bot%20applications.commands)", "inline": False},
            {"name": "Permissions", "value": "• Read Messages\n• Send Messages\n• Read Message History\n• Use Slash Commands", "inline": False}
        ]
    )
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="help", description="Show help information")
async def help_command(interaction: discord.Interaction):
    """Show help information"""
    embed = create_embed(
        "❓ Bandit Bot Help",
        "I automatically monitor Bandit Camp's Discord and Twitter for promotion codes and funded battles.\n\n"
        "**Commands:**\n"
        "• `/setchannel` - Set where I post alerts (requires Manage Server)\n"
        "• `/codes` - Show all found promotion codes\n"
        "• `/stats` - Show bot statistics\n"
        "• `/invite` - Get an invite link for the bot\n"
        "• `/help` - Show this message\n\n"
        "I was created by **Lowkey** to help the Bandit Camp community!",
        Colors.INFO
    )
    
    await interaction.response.send_message(embed=embed)

# Error handling
@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    elif isinstance(error, commands.MissingPermissions):
        embed = create_embed(
            "Permission Denied",
            "You don't have permission to use this command.",
            Colors.ERROR
        )
        await ctx.send(embed=embed, delete_after=10)
    else:
        logger.error(f"Command error: {error}")
        embed = create_embed(
            "An Error Occurred",
            "Something went wrong while executing that command.",
            Colors.ERROR
        )
        await ctx.send(embed=embed, delete_after=10)

# Start the bot
if __name__ == "__main__":
    # Start background tasks after bot is ready
    @bot.event
    async def on_ready():
        if not hasattr(bot, 'start_time'):
            bot.start_time = datetime.now()
            post_new_items.start()
        
        await bot.tree.sync()
        logger.info(f'{bot.user} is now online!')
    
    # Get token from environment variable
    token = os.getenv('DISCORD_BOT_TOKEN')
    if not token:
        logger.error("DISCORD_BOT_TOKEN environment variable not set!")
        exit(1)
    
    # Run the bot
    try:
        bot.run(token)
    except Exception as e:
        logger.error(f"Failed to start bot: {e}")