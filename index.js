require('dotenv').config();
const { Client, GatewayIntentBits } = require('discord.js');
const express = require('express');

const app = express();
const PORT = process.env.PORT || 10000;

// Health endpoint so Render + keep-alive works
app.get('/', (req, res) => {
  res.send('TEST BOT is online');
});

app.listen(PORT, () => {
  console.log(`Server running on port ${PORT}`);
});

// Discord Bot
const client = new Client({
  intents: [
    GatewayIntentBits.Guilds,
    GatewayIntentBits.GuildMessages,
    GatewayIntentBits.MessageContent
  ]
});

client.once('ready', () => {
  console.log(`Logged in as ${client.user.tag}`);
});

client.on('messageCreate', (message) => {
  if (message.author.bot) return;

  if (message.content === '!ping') {
    message.reply('Pong from Test Server Bot!');
  }
});

client.login(process.env.DISCORD_TOKEN);
