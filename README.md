## A fairly capable touchscreen homemenu application written in python. 
This project started as an attempt to make a capable mp3 player out of a raspberry pi 3a+ with the 4dsystems 4DPi-24-HAT. It quickly evolved into an entire user interface. It's inspired by the 3ds bottom screen homescreen for the app layout. 

Features: 
  - Touchscreen support
  - Simple large icons for applications
  - A selection of games including tic-80 support
  - gallery app
  - Draw app
  - Music player with visualizer and cover art downloader
  - Settings app
  - Clock app
  - Calculator
  - Shortcut to the default file explorer
  - Torch (turns the screen white)
  - Browser integration
  - On screen keyboard
  - TV/external screen support using the small screen as a trackpad or presentation remote
  - Document viewer which can show slides on external displays trough the HDMI port on the pi
  - Themes
  - And more stuff i probably forgot to mention
Images of the homemenu can be found in this repository.

## Important sidenotes:
  The application is optimized for running on a raspberry pi 3 A+ with 512mb ram running 4dsystem's 4DPi-24-HAT screen which has extra additional buttons which are used to open the home menu, and bring up the on screen keyboard.
  4dsystem's custom kernel only works on 32bit operating systems. Porting the driver to 64bit will probably be my next project.

  *4dsystem's 4DPi-24-HAT screen https://resources.4dsystems.com.au/datasheets/4dpi/4DPi-24-HAT/
  
# Installation
  To install just copy this repository and run the install script.
  
  ``` 
  git clone https://github.com/FilipoDeveloperMan/Homemenu.git 
  cd Homemenu 
  ./install.sh 
  ```
# DISCLAIMER
  This program was created using generative AI.
