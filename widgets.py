import sys
import os
from datetime import datetime
from pathlib import Path

from PyQt6 .QtWidgets import (
QFrame ,QVBoxLayout ,QHBoxLayout ,QLabel ,QLineEdit ,QPushButton ,
QComboBox ,QScrollArea ,QWidget ,QToolButton ,QMenu ,QDialog ,
QFileDialog ,QMessageBox ,QInputDialog ,QCheckBox ,QGridLayout ,QSizePolicy ,
QTabWidget ,QStackedWidget ,QSplitter ,QPlainTextEdit ,QListWidget ,QApplication ,
QListWidgetItem
)
from PyQt6 .QtCore import Qt ,pyqtSignal ,QTimer ,QEvent ,QSettings ,QVariantAnimation ,QEasingCurve ,QObject ,QThread
from PyQt6 .QtGui import QAction ,QKeySequence ,QIcon ,QColor ,QPalette ,QPixmap


from config import (
SETTINGS ,TOOL_TYPES ,THEME ,save_settings ,load_settings ,
save_categories ,save_tools ,DEFAULT_CATEGORIES ,
SHORTCUTS_FILE ,
)
from utils import (
fuzzy_search ,is_tool_favorited ,add_favorite_tool ,remove_favorite_tool ,
)
from core.ai_installer import AIInstallEngine ,InstallError
from core.ai_install_manager import AIInstallManager
from core.health_center import HealthCenter
from core.llm_client import normalize_profile, normalize_profiles, validate_profile
from core.mcp_manager import McpManager, McpStateError
from core.tool_manual import (
format_command_examples ,infer_origin ,infer_purpose ,resolve_command_examples ,
)

FORBIDDEN_CATEGORIES =["","最近启动","我的收藏","全部工具"]
FORBIDDEN_HOTKEYS ={
'ctrl+c','ctrl+v','ctrl+x','ctrl+z','ctrl+y','ctrl+f'
}


class McpConnectionWorker (QObject ):
    finished =pyqtSignal (object )

    def __init__ (self ,manager ):
        super ().__init__ ()
        self .manager =manager

    def run (self ):
        try :
            result =self .manager .test_connection ()
        except Exception as exc :
            result ={"ok":False ,"code":"connection_failed","message":str (exc )}
        self .finished .emit (result )

class HomeDashboard (QFrame ):
    section_selected =pyqtSignal (str )

    def __init__ (self ,parent =None ):
        super ().__init__ (parent )
        self .setObjectName ("homeDashboard")
        layout =QHBoxLayout (self )
        layout .setContentsMargins (16 ,12 ,16 ,12 )
        layout .setSpacing (12 )

        identity =QVBoxLayout ()
        identity .setSpacing (0 )
        eyebrow =QLabel ("每日工作台")
        eyebrow .setObjectName ("homeEyebrow")
        self .headline =QLabel ("今天从哪里开始？")
        self .headline .setObjectName ("homeHeadline")
        identity .addWidget (eyebrow )
        identity .addWidget (self .headline )
        layout .addLayout (identity )
        layout .addSpacing (8 )

        self .metric_labels ={}
        for key ,caption in (
        ("total","目录"),("favorites","收藏"),
        ("installed","AI安装"),("unhealthy","异常")
        ):
            box =QVBoxLayout ()
            box .setSpacing (0 )
            value =QLabel ("0")
            value .setObjectName ("homeMetricValue")
            label =QLabel (caption )
            label .setObjectName ("homeMetricLabel")
            box .addWidget (value )
            box .addWidget (label )
            layout .addLayout (box )
            self .metric_labels [key ]=value
        layout .addStretch ()

        self .buttons ={}
        for key ,text in (
        ("smart","精选"),("recent","最近"),
        ("favorites","收藏"),("installed","新安装"),
        ("frequent","常用"),("unhealthy","异常")
        ):
            button =QPushButton (text )
            button .setObjectName ("homeSectionButton")
            button .setCheckable (True )
            button .clicked .connect (
            lambda _checked =False ,section =key :
            self .select_section (section ,emit =True )
            )
            layout .addWidget (button )
            self .buttons [key ]=button
        self .select_section ("smart",emit =False )

    def set_metrics (self ,metrics ):
        for key ,label in self .metric_labels .items ():
            label .setText (str (metrics .get (key ,0 )))
        unhealthy =int (metrics .get ("unhealthy",0 )or 0 )
        self .headline .setText (
        f"{unhealthy} 项需要处理"if unhealthy else"工具状态正常 · 快速继续工作"
        )

    def select_section (self ,section ,emit =False ):
        for key ,button in self .buttons .items ():
            button .setChecked (key ==section )
        if emit :
            self .section_selected .emit (section )


class ToolDetailDrawer (QFrame ):
    launch_requested =pyqtSignal (dict )
    edit_requested =pyqtSignal (dict )
    favorite_requested =pyqtSignal (dict )
    close_requested =pyqtSignal ()

    def __init__ (self ,root ,parent =None ):
        super ().__init__ (parent )
        self .root =os .path .abspath (root )
        self .tool =None
        self .resolved_path =""
        self .command_examples =[]
        self .setObjectName ("toolDetailDrawer")
        self .setFixedWidth (410 )

        layout =QVBoxLayout (self )
        layout .setContentsMargins (20 ,18 ,20 ,18 )
        layout .setSpacing (11 )

        top =QHBoxLayout ()
        marker =QLabel ("工具手册")
        marker .setObjectName ("detailEyebrow")
        close =QPushButton ("×")
        close .setObjectName ("detailClose")
        close .setFixedSize (30 ,30 )
        close .clicked .connect (self .close_requested )
        top .addWidget (marker )
        top .addStretch ()
        top .addWidget (close )
        layout .addLayout (top )

        self .name =QLabel ("选择一个工具")
        self .name .setObjectName ("detailName")
        self .name .setWordWrap (True )
        layout .addWidget (self .name )
        self .meta =QLabel ("")
        self .meta .setObjectName ("detailMeta")
        self .meta .setWordWrap (True )
        layout .addWidget (self .meta )

        self .origin =QLabel ("")
        self .origin .setObjectName ("detailOrigin")
        self .origin .setWordWrap (True )
        layout .addWidget (self .origin )

        self .description =QLabel ("")
        self .description .setObjectName ("detailDescription")
        self .description .setWordWrap (True )
        layout .addWidget (self .description )

        self .intel =QPlainTextEdit ()
        self .intel .setObjectName ("detailIntel")
        self .intel .setReadOnly (True )
        layout .addWidget (self .intel ,1 )

        command_header =QFrame ()
        command_header .setObjectName ("detailSection")
        command_header_layout =QHBoxLayout (command_header )
        command_header_layout .setContentsMargins (0 ,0 ,0 ,0 )
        command_title =QLabel ("常用命令 · 仅展示，不执行")
        command_title .setObjectName ("detailSectionTitle")
        self .copy_commands_button =QPushButton ("复制命令")
        self .copy_commands_button .setObjectName ("detailCopy")
        self .copy_commands_button .clicked .connect (self .copy_commands )
        command_header_layout .addWidget (command_title )
        command_header_layout .addStretch ()
        command_header_layout .addWidget (self .copy_commands_button )
        self .commands =QPlainTextEdit ()
        self .commands .setObjectName ("detailCommands")
        self .commands .setReadOnly (True )
        self .commands .setMaximumHeight (190 )
        layout .addWidget (command_header )
        layout .addWidget (self .commands )
        self .command_header =command_header

        self .favorite =QPushButton ("☆  收藏")
        self .favorite .setObjectName ("secondaryAction")
        self .favorite .clicked .connect (self .request_favorite )
        self .folder =QPushButton ("打开目录")
        self .folder .setObjectName ("secondaryAction")
        self .folder .clicked .connect (self .open_folder )
        secondary =QHBoxLayout ()
        secondary .addWidget (self .favorite )
        secondary .addWidget (self .folder )
        layout .addLayout (secondary )

        self .edit =QPushButton ("编辑配置")
        self .edit .setObjectName ("secondaryAction")
        self .edit .clicked .connect (self .request_edit )
        self .launch =QPushButton ("明确启动  →")
        self .launch .setObjectName ("aiPrimaryAction")
        self .launch .clicked .connect (self .request_launch )
        actions =QHBoxLayout ()
        actions .addWidget (self .edit )
        actions .addWidget (self .launch ,1 )
        layout .addLayout (actions )

    def set_tool (self ,tool ,details ,health ="ok"):
        self .tool =dict (tool )
        self .name .setText (str (tool .get ("name","未命名工具")))
        self .meta .setText (
        f"{tool.get('category','未分类')}  /  {tool.get('type','未知类型')}  /  "
        f"{'就绪' if health in ('ok','healthy','unknown') else health}"
        )
        self .description .setText (infer_purpose (tool ))
        self .origin .setText (f"来源：{infer_origin(tool)}")
        raw_path =str (tool .get ("path","")or"")
        normalized =raw_path .replace ("\\","/")
        if normalized .casefold ().startswith ("/tools/"):
            self .resolved_path =os .path .join (
            self .root ,normalized .lstrip ("/").replace ("/",os .sep )
            )
        else :
            self .resolved_path =raw_path
        last_used =float (details .get ("last_used",0 )or 0 )
        last_text =(
        datetime .fromtimestamp (last_used ).strftime ("%Y-%m-%d %H:%M")
        if last_used else"从未启动"
        )
        tags ="、".join (str (tag )for tag in tool .get ("tags",[])if tag )or"无"
        templates =details .get ("templates",{})or{}
        template_names ="、".join (templates .keys ())or"无"
        intel_text =(
        f"入口\n{self.resolved_path or tool.get('url','未配置')}\n\n"
        f"使用\n{details.get('count',0)} 次 · {last_text}\n\n"
        f"标签\n{tags}\n\n"
        f"参数模板\n{template_names}"
        )
        official_url =str (tool .get ("official_url","")or"").strip ()
        usage_notes =str (tool .get ("usage_notes","")or"").strip ()
        if official_url :
            intel_text +=f"\n\n官方地址\n{official_url}"
        if usage_notes :
            intel_text +=f"\n\n使用提示\n{usage_notes}"
        self .intel .setPlainText (intel_text )
        self .command_examples =resolve_command_examples (tool )
        has_commands =bool (self .command_examples )
        self .commands .setPlainText (format_command_examples (self .command_examples ))
        self .command_header .setVisible (has_commands )
        self .commands .setVisible (has_commands )
        favorite =bool (details .get ("favorite",False ))
        self .favorite .setText ("★  已收藏"if favorite else"☆  收藏")
        self .folder .setEnabled (
        bool (self .resolved_path )and os .path .exists (self .resolved_path )
        )

    def request_launch (self ):
        if self .tool :
            self .launch_requested .emit (self .tool )

    def request_edit (self ):
        if self .tool :
            self .edit_requested .emit (self .tool )

    def request_favorite (self ):
        if self .tool :
            self .favorite_requested .emit (self .tool )

    def copy_commands (self ):
        commands =[item ["command"]for item in self .command_examples if item .get ("command")]
        if not commands :
            return
        QApplication .clipboard ().setText ("\n".join (commands ))
        self .copy_commands_button .setText ("已复制")
        QTimer .singleShot (1400 ,lambda :self .copy_commands_button .setText ("复制命令"))

    def open_folder (self ):
        if not self .resolved_path :
            return
        target =(
        self .resolved_path if os .path .isdir (self .resolved_path )
        else os .path .dirname (self .resolved_path )
        )
        if target and os .path .exists (target ):
            os .startfile (target )


class _AnimatedMenuItem (QWidget ):
    def __init__ (self ,text ,danger =False ,parent =None ):
        super ().__init__ (parent )
        self ._danger =danger 
        self ._t =0.0 
        self ._label =QLabel (text ,self )
        self ._label .setAlignment (Qt .AlignmentFlag .AlignVCenter |Qt .AlignmentFlag .AlignLeft )
        lay =QHBoxLayout (self )
        lay .setContentsMargins (12 ,7 ,12 ,7 )
        lay .setSpacing (8 )
        lay .addWidget (self ._label )
        self .setCursor (Qt .CursorShape .PointingHandCursor )

        self ._anim =QVariantAnimation (self )
        self ._anim .setDuration (140 )
        self ._anim .setEasingCurve (QEasingCurve .Type .OutCubic )

        def _on_val (v ):
            self ._t =float (v )
            self ._apply_style ()

        self ._anim .valueChanged .connect (_on_val )
        self ._apply_style ()

    def _theme (self ):
        try :
            return THEME or {}
        except Exception :
            return {}

    def _apply_style (self ):
        theme =self ._theme ()
        base =QColor (theme .get ('dropdown','rgba(25,25,32,0.96)'))
        hover =QColor (theme .get ('hover','rgba(255,255,255,0.10)'))
        text =QColor (theme .get ('text','#E7E7F2'))
        primary =QColor (theme .get ('primary','#7C5CFF'))
        danger =QColor (255 ,90 ,110 )

        a =int (18 +55 *self ._t )
        bg =QColor (hover )
        bg .setAlpha (a )
        fg =danger if self ._danger else text 
        if self ._t >0.001 and not self ._danger :
            try :
                fg =QColor (primary )
            except Exception :
                pass 

        self .setStyleSheet (
        "QWidget {"
        f"background-color: rgba({bg .red ()},{bg .green ()},{bg .blue ()},{bg .alpha ()});"
        "border-radius: 10px;"
        "}"
        )
        self ._label .setStyleSheet (
        "QLabel {"
        f"color: rgba({fg .red ()},{fg .green ()},{fg .blue ()},{fg .alpha ()});"
        "font-size: 12px;"
        "}"
        )

    def enterEvent (self ,e ):
        try :
            self ._anim .stop ()
        except Exception :
            pass 
        self ._anim .setStartValue (self ._t )
        self ._anim .setEndValue (1.0 )
        self ._anim .start ()
        super ().enterEvent (e )

    def leaveEvent (self ,e ):
        try :
            self ._anim .stop ()
        except Exception :
            pass 
        self ._anim .setStartValue (self ._t )
        self ._anim .setEndValue (0.0 )
        self ._anim .start ()
        super ().leaveEvent (e )


def _animate_menu_show (menu :QMenu ):
    try :
        menu .setWindowOpacity (0.0 )
    except Exception :
        return 

    anim =QVariantAnimation (menu )
    anim .setDuration (140 )
    anim .setEasingCurve (QEasingCurve .Type .OutCubic )
    base_pos =menu .pos ()
    lift =6 

    def _on (v ):
        t =float (v )
        try :
            menu .setWindowOpacity (t )
        except Exception :
            pass 
        try :
            menu .move (base_pos .x (),base_pos .y ()+int (lift *(1.0 -t )))
        except Exception :
            pass 

    anim .valueChanged .connect (_on )

    def _start ():
        try :
            nonlocal base_pos 
            base_pos =menu .pos ()
        except Exception :
            pass 
        anim .setStartValue (0.0 )
        anim .setEndValue (1.0 )
        anim .start ()

    QTimer .singleShot (0 ,_start )


def _add_animated_action (menu :QMenu ,text :str ,trigger_fn ,danger =False ):
    act =QAction (text ,menu )
    if trigger_fn is not None :
        act .triggered .connect (trigger_fn )
    try :
        from PyQt6 .QtWidgets import QWidgetAction 
        wa =QWidgetAction (menu )
        w =_AnimatedMenuItem (text ,danger =danger ,parent =menu )
        wa .setDefaultWidget (w )
        wa .triggered .connect (act .trigger )
        menu .addAction (wa )
        return wa 
    except Exception :
        menu .addAction (act )
        return act 


if sys .platform .startswith ('win'):
    CREATE_NEW_CONSOLE =0x00000010 
else :
    CREATE_NEW_CONSOLE =0 


class TitleBar (QWidget ):
    def __init__ (self ,parent =None ):
        super ().__init__ (parent )
        self .parent =parent 
        self .setObjectName ("titleBar")
        self .init_ui ()

    def init_ui (self ):
        lay =QHBoxLayout (self )
        lay .setContentsMargins (0 ,0 ,0 ,0 )
        lay .setSpacing (5 )

        self .brand_mark =QLabel (self )
        self .brand_mark .setObjectName ("brandMark")
        self .brand_mark .setAlignment (Qt .AlignmentFlag .AlignCenter )
        avatar =QPixmap (
        os .path .join (os .path .dirname (os .path .abspath (__file__ )),
        "OnlySearch","assets","foxtools.png")
        )
        if not avatar .isNull ():
            self .brand_mark .setPixmap (
            avatar .scaled (30 ,30 ,
            Qt .AspectRatioMode .KeepAspectRatioByExpanding ,
            Qt .TransformationMode .SmoothTransformation )
            )
            self .brand_mark .setScaledContents (True )
        else :
            self .brand_mark .setText ("狐")
        self .brand_mark .setStyleSheet (
        "background:#F2A900; color:#111315; border-radius:6px;"
        "font-family:'Bahnschrift SemiCondensed'; font-size:13px;"
        "font-weight:800; margin-left:12px;"
        )
        lay .addWidget (self .brand_mark )

        self .title_label =QLabel ("ONLYTOOLS",self )
        self .title_label .setObjectName ("brandTitle")
        lay .addWidget (self .title_label )

        self .team_info =QLabel ("安全工作台",self )
        self .team_info .setObjectName ("brandMeta")
        lay .addWidget (self .team_info )

        lay .addStretch ()

        self .perf_label =QLabel ("CPU --% | 内存 --MB",self )
        self .perf_label .setAlignment (Qt .AlignmentFlag .AlignVCenter |Qt .AlignmentFlag .AlignRight )
        self .perf_label .setStyleSheet ("font-size:12px; padding-right:10px;")
        self .perf_label .setMinimumWidth (180 )
        lay .addWidget (self .perf_label )

        self .btn_min =QPushButton ("🗕")
        self .btn_min .setObjectName ("titleButton")
        self .btn_min .clicked .connect (self .parent .showMinimized )

        self .btn_max =QPushButton ("🗖")
        self .btn_max .setObjectName ("titleButton")
        self .btn_max .clicked .connect (self .toggle_maximize )

        self .btn_close =QPushButton ("✕")
        self .btn_close .setObjectName ("titleButton")
        self .btn_close .clicked .connect (self .handle_close )

        lay .addWidget (self .btn_min )
        lay .addWidget (self .btn_max )
        lay .addWidget (self .btn_close )

        self .setFixedHeight (54 )
        self .dragging =False 
        self .drag_position =None 

    def toggle_maximize (self ):
        if self .parent .isMaximized ():
            self .parent .showNormal ()
            self .btn_max .setText ("🗖")
        else :
            self .parent .showMaximized ()
            self .btn_max .setText ("🗗")

    def handle_close (self ):
        self .parent .close ()

    def mousePressEvent (self ,e ):
        if e .button ()==Qt .MouseButton .LeftButton :
            self .dragging =True 
            self .drag_position =e .globalPosition ().toPoint ()-self .parent .pos ()

    def mouseMoveEvent (self ,e ):
        if self .dragging and not self .parent .isMaximized ():
            self .parent .move (e .globalPosition ().toPoint ()-self .drag_position )

    def mouseReleaseEvent (self ,e ):
        self .dragging =False 

    def mouseDoubleClickEvent (self ,e ):
        if e .button ()==Qt .MouseButton .LeftButton :
            self .toggle_maximize ()


class CommandLineEdit (QLineEdit ):
    navigate =pyqtSignal (int )
    dismissed =pyqtSignal ()

    def keyPressEvent (self ,event ):
        if event .key ()==Qt .Key .Key_Down :
            self .navigate .emit (1 )
            event .accept ()
            return
        if event .key ()==Qt .Key .Key_Up :
            self .navigate .emit (-1 )
            event .accept ()
            return
        if event .key ()==Qt .Key .Key_Escape :
            self .dismissed .emit ()
            event .accept ()
            return
        super ().keyPressEvent (event )


class SearchBar (QFrame ):
    search_changed =pyqtSignal (str )
    submitted =pyqtSignal (str )
    navigate_requested =pyqtSignal (int )
    dismissed =pyqtSignal ()

    def __init__ (self ,parent =None ):
        super ().__init__ (parent )
        self .init_ui ()
        self .search_timer =QTimer ()
        self .search_timer .setSingleShot (True )
        self .search_timer .timeout .connect (self .emit_search )

    def init_ui (self ):
        lay =QHBoxLayout (self )
        lay .setContentsMargins (0 ,0 ,0 ,0 )
        lay .setSpacing (6 )

        lab_icon =QLabel ("⌕",self )
        lab_icon .setObjectName ("searchGlyph")
        lay .addWidget (lab_icon )

        self .search_input =CommandLineEdit ()
        self .search_input .setObjectName ("commandSearch")
        self .search_input .setPlaceholderText ("搜索工具、标签或命令…   Ctrl + F")
        self .search_input .textChanged .connect (self .on_text_changed )
        self .search_input .returnPressed .connect (
        lambda :self .submitted .emit (self .search_input .text ())
        )
        self .search_input .navigate .connect (self .navigate_requested )
        self .search_input .dismissed .connect (self .dismissed )
        lay .addWidget (self .search_input )

    def on_text_changed (self ,text ):
        self .search_timer .stop ()
        stripped =str (text or "").lstrip ()
        if stripped .startswith (">")or any (
            token in stripped for token in (
            "分类:","分类：","类型:","类型：",
            "标签:","标签：","状态:","状态：",
            "category:","type:","tag:","status:"
            )
        ):
            self .search_changed .emit (text )
        else :
            self .search_timer .start (300 )

    def emit_search (self ):
        self .search_changed .emit (self .search_input .text ())


class CommandSuggestionPanel (QFrame ):
    command_chosen =pyqtSignal (str )

    def __init__ (self ,parent =None ):
        super ().__init__ (parent )
        self .setObjectName ("commandSuggestionPanel")
        layout =QVBoxLayout (self )
        layout .setContentsMargins (6 ,6 ,6 ,6 )
        layout .setSpacing (0 )
        self .list =QListWidget ()
        self .list .setObjectName ("commandSuggestionList")
        self .list .itemActivated .connect (self .activate_item )
        self .list .itemClicked .connect (self .activate_item )
        layout .addWidget (self .list )
        self .hide ()

    def set_commands (self ,commands ):
        self .list .clear ()
        for command in commands :
            item =QListWidgetItem (
            f"{command.trigger}    {command.title}\n"
            f"      {command.description}"
            )
            item .setData (Qt .ItemDataRole .UserRole ,command .key )
            self .list .addItem (item )
        if self .list .count ():
            self .list .setCurrentRow (0 )
            self .setFixedHeight (min (286 ,12 +self .list .count ()*46 ))
            self .show ()
        else :
            self .hide ()

    def move_selection (self ,direction ):
        if not self .isVisible ()or not self .list .count ():
            return
        row =(self .list .currentRow ()+int (direction ))%self .list .count ()
        self .list .setCurrentRow (row )

    def activate_current (self )->bool:
        if not self .isVisible ():
            return False
        item =self .list .currentItem ()
        if item is None :
            return False
        self .activate_item (item )
        return True

    def activate_item (self ,item ):
        key =str (item .data (Qt .ItemDataRole .UserRole )or"")
        if key :
            self .command_chosen .emit (key )


class CategoryButton (QPushButton ):
    def __init__ (self ,text ,panel ,is_user_category =True ,category_key =None ):
        super ().__init__ (text )
        self .panel =panel 
        self .setObjectName ("categoryBtn")
        self .setCheckable (True )
        self .setContextMenuPolicy (Qt .ContextMenuPolicy .CustomContextMenu )
        self .customContextMenuRequested .connect (self .show_menu )
        self .is_user_category =is_user_category 
        self .category_key =category_key 
        self .setCursor (Qt .CursorShape .PointingHandCursor )

    def show_menu (self ,pos ):
        menu =QMenu (self )
        _add_animated_action (menu ,"新建分类",self .add_cat )

        try :
            menu .aboutToShow .connect (lambda :_animate_menu_show (menu ))
        except Exception :
            pass 

        if self .category_key not in ("我的收藏","最近启动")and self .category_key !="":
            menu .addSeparator ()
            act_rename =_add_animated_action (menu ,"重命名",self .rename_cat )
            act_del =_add_animated_action (menu ,"删除",self .del_cat ,danger =True )
            menu .addSeparator ()
            _add_animated_action (menu ,"上移",self .move_up )
            _add_animated_action (menu ,"下移",self .move_down )

        menu .exec (self .mapToGlobal (pos ))

    def add_cat (self ):
        if hasattr (self .panel ,"category_added"):
            self .panel .category_added .emit ("")

    def rename_cat (self ):
        old_key =self .category_key 
        diag =QInputDialog (self )
        diag .setWindowTitle ("重命名分类")
        diag .setLabelText ("新的分类名称:")
        diag .setTextValue (old_key )
        if diag .exec ()==QDialog .DialogCode .Accepted :
            newval =diag .textValue ().strip ()
            if newval and newval !=old_key :
                if hasattr (self .panel ,"category_renamed"):
                    self .panel .category_renamed .emit (old_key ,newval )

    def del_cat (self ):
        cat_to_del =self .category_key 
        if hasattr (self .panel ,"category_deleted"):
            self .panel .category_deleted .emit (cat_to_del )

    def move_up (self ):
        if hasattr (self .panel ,"category_move"):
            self .panel .category_move .emit (self .category_key ,-1 )

    def move_down (self ):
        if hasattr (self .panel ,"category_move"):
            self .panel .category_move .emit (self .category_key ,1 )


class CategoryPanel (QFrame ):
    category_selected =pyqtSignal (str )
    category_renamed =pyqtSignal (str ,str )
    category_deleted =pyqtSignal (str )
    category_added =pyqtSignal (str )
    category_move =pyqtSignal (str ,int )

    def __init__ (self ,categories ,parent =None ):
        super ().__init__ (parent )
        self .categories =categories 
        self .current_button =None 
        self .buttons ={}
        self .extra_btns ={}
        self .init_ui ()

    def init_ui (self ):
        self .setObjectName ("navigationRail")
        self .setContextMenuPolicy (Qt .ContextMenuPolicy .CustomContextMenu )
        self .customContextMenuRequested .connect (self .show_panel_menu )

        lay =QVBoxLayout (self )
        lay .setContentsMargins (0 ,0 ,0 ,0 )
        lay .setSpacing (0 )

        self .scroll =QScrollArea ()
        self .scroll .setWidgetResizable (True )
        self .scroll .setHorizontalScrollBarPolicy (Qt .ScrollBarPolicy .ScrollBarAlwaysOff )

        self .container =QWidget ()
        self .container .setObjectName ("categoryContainer")
        self .container_layout =QVBoxLayout (self .container )
        self .container_layout .setContentsMargins (10 ,16 ,10 ,14 )
        self .container_layout .setSpacing (4 )

        nav_label =QLabel ("工作台")
        nav_label .setObjectName ("navSectionLabel")
        self .container_layout .addWidget (nav_label )

        home_btn =CategoryButton (
        "⌂  工作台",self ,is_user_category =False ,category_key ="__home__"
        )
        home_btn .clicked .connect (
        lambda :self .on_click (home_btn ,"__home__")
        )
        home_btn .setChecked (True )
        self .buttons ["__home__"]=home_btn
        self .container_layout .addWidget (self ._wrap_cat_row (home_btn ))

        all_btn =CategoryButton ("▦  全部工具",self ,is_user_category =False ,category_key ="")
        all_btn .clicked .connect (lambda :self .on_click (all_btn ,""))
        self .buttons [""]=all_btn 
        self .container_layout .addWidget (self ._wrap_cat_row (all_btn ))

        self .update_categories (self .categories )

        self .container_layout .addStretch ()
        self .scroll .setWidget (self .container )
        lay .addWidget (self .scroll )
        self .setLayout (lay )

    def show_panel_menu (self ,pos ):
        menu =QMenu (self )
        _add_animated_action (menu ,"新建分类",lambda :self .category_added .emit (""))

        try :
            menu .aboutToShow .connect (lambda :_animate_menu_show (menu ))
        except Exception :
            pass 

        menu .exec (self .mapToGlobal (pos ))

    def _wrap_cat_row (self ,btn ,extra_btn =None ):
        row =QWidget ()
        hl =QHBoxLayout (row )
        hl .setContentsMargins (0 ,0 ,0 ,0 )
        hl .setSpacing (0 )
        hl .addWidget (btn )
        if extra_btn :
            hl .addStretch ()
            hl .addWidget (extra_btn )
        return row 

    def update_categories (self ,categories ,category_counts =None ):
        if category_counts is None :
            category_counts ={}

        current_cat ="__home__"
        if hasattr (self ,'current_button')and self .current_button :
            current_cat =str (
            getattr (self .current_button ,"category_key","")or ""
            )

        for c ,btn in list (self .buttons .items ()):
            if c not in ("","__home__"):
                widget =btn .parentWidget ()
                self .container_layout .removeWidget (widget )
                widget .deleteLater ()
                del self .buttons [c ]
        self .extra_btns .clear ()

        ordered =[]
        if "最近启动"in categories :
            ordered .append ("最近启动")
        if "我的收藏"in categories :
            ordered .append ("我的收藏")
        ordered +=[cat for cat in categories if cat not in ("我的收藏","最近启动")and cat ]

        for cat in ordered :
            cc =category_counts .get (cat ,0 )
            icon ={
            "最近启动":"◷","我的收藏":"★","网页工具":"◎",
            "信息收集工具":"⌁","抓包与代理工具":"⇄",
            "漏洞扫描与利用工具":"⌖","框架漏洞利用工具":"◇",
            "爆破工具":"▤","免杀工具":"◈","后渗透工具":"↯",
            "其他工具":"＋",
            }.get (cat ,"·")
            text =f"{icon}  {cat}"
            if cc >0 :
                text +=f" ({cc})"
            is_user_cat =(cat not in DEFAULT_CATEGORIES or cat in ("我的收藏","最近启动"))
            cb =CategoryButton (
            text ,self ,is_user_category =is_user_cat ,category_key =cat 
            )
            cb .clicked .connect (lambda _ ,b =cb ,n =cat :self .on_click (b ,n ))
            self .buttons [cat ]=cb 
            self .container_layout .insertWidget (
            self .container_layout .count ()-1 ,
            self ._wrap_cat_row (cb )
            )

        all_count =category_counts .get ("",None )
        if all_count is not None :
            self .buttons [""].setText (f"▦  全部工具 ({all_count})")
        else :
            self .buttons [""].setText ("▦  全部工具")
        self .buttons ["__home__"].setText ("⌂  工作台")

        if current_cat in self .buttons :
            self .on_click (self .buttons [current_cat ],current_cat )
        else :
            self .on_click (self .buttons ["__home__"],"__home__")

    def on_click (self ,btn ,cat ):
        for b in self .buttons .values ():
            if b !=btn :
                b .setChecked (False )
        btn .setChecked (True )
        self .current_button =btn 
        self .category_selected .emit (cat )


class _InstallPrepareWorker (QObject ):
    progress =pyqtSignal (str )
    completed =pyqtSignal (object )
    failed =pyqtSignal (str )

    def __init__ (self ,engine ,plan ):
        super ().__init__ ()
        self .engine =engine
        self .plan =plan

    def run (self ):
        try :
            self .completed .emit (
            self .engine .prepare (self .plan ,self .progress .emit )
            )
        except Exception as exc :
            self .failed .emit (str (exc ))


class AIInstallDialog (QDialog ):
    def __init__ (self ,categories ,repository ,parent =None ):
        super ().__init__ (parent )
        self .engine =AIInstallEngine (
        os .path .dirname (os .path .abspath (__file__)),repository
        )
        self .prepared_plan =None
        self .prepare_thread =None
        self .prepare_worker =None
        self .setWindowTitle ("OnlyTools · AI 安装舱")
        self .setObjectName ("aiInstallDialog")
        self .resize (760 ,700 )

        lay =QVBoxLayout (self )
        lay .setContentsMargins (28 ,24 ,28 ,24 )
        lay .setSpacing (14 )

        eyebrow =QLabel ("智能安装舱  /  测试版")
        eyebrow .setObjectName ("aiEyebrow")
        lay .addWidget (eyebrow )

        title =QLabel ("把安装来源交给 OnlyTools")
        title .setObjectName ("aiTitle")
        lay .addWidget (title )

        subtitle =QLabel (
        "粘贴 GitHub、HTTPS 压缩包直链、下载命令，或选择本地压缩包。"
        "OnlyTools 只解析来源，不执行粘贴的命令。"
        )
        subtitle .setObjectName ("aiSubtitle")
        subtitle .setWordWrap (True )
        lay .addWidget (subtitle )

        self .source =QPlainTextEdit ()
        self .source .setObjectName ("aiSource")
        self .source .setPlaceholderText (
        "例如：https://github.com/shadow1ng/fscan/releases/latest\n"
        "或：curl / wget / PowerShell / git clone 下载文本"
        )
        lay .addWidget (self .source )

        source_actions =QHBoxLayout ()
        browse =QPushButton ("选择本地压缩包")
        browse .setObjectName ("secondaryAction")
        browse .clicked .connect (self .browse_archive )
        source_actions .addWidget (browse )
        source_actions .addWidget (QLabel ("分类"))
        self .category =QComboBox ()
        real_categories =[
        item for item in categories
        if item not in ("最近启动","我的收藏")
        ]
        self .category .addItems (real_categories )
        if "其他工具"in real_categories :
            self .category .setCurrentText ("其他工具")
        self .category .currentTextChanged .connect (self .update_preview )
        source_actions .addWidget (self .category ,1 )
        lay .addLayout (source_actions )

        self .plan =QLabel ("等待输入 · 尚未下载、解压或写入任何文件")
        self .plan .setObjectName ("aiPlan")
        self .plan .setWordWrap (True )
        lay .addWidget (self .plan )

        metadata =QHBoxLayout ()
        metadata .addWidget (QLabel ("工具名称"))
        self .install_name =QLineEdit ()
        self .install_name .setPlaceholderText ("准备后可修改")
        self .install_name .textChanged .connect (self .update_preview )
        metadata .addWidget (self .install_name ,1 )
        metadata .addWidget (QLabel ("启动类型"))
        self .install_type =QComboBox ()
        self .install_type .addItems (list (TOOL_TYPES ))
        self .install_type .currentTextChanged .connect (self .update_preview )
        metadata .addWidget (self .install_type )
        lay .addLayout (metadata )

        scope_row =QHBoxLayout ()
        scope_row .addWidget (QLabel ("安装范围"))
        self .install_scope =QComboBox ()
        self .install_scope .addItem ("完整保留安装包（最稳妥）","full")
        self .install_scope .addItem ("仅安装所选入口所在目录（节省空间）","entry_dir")
        self .install_scope .currentIndexChanged .connect (self .update_preview )
        scope_row .addWidget (self .install_scope ,1 )
        self .scope_size =QLabel ("等待空间分析")
        self .scope_size .setObjectName ("scopeSize")
        scope_row .addWidget (self .scope_size )
        lay .addLayout (scope_row )

        self .candidate =QComboBox ()
        self .candidate .setObjectName ("aiCandidate")
        self .candidate .setEnabled (False )
        self .candidate .currentIndexChanged .connect (self .on_candidate_changed )
        lay .addWidget (self .candidate )

        self .preview =QPlainTextEdit ()
        self .preview .setObjectName ("aiPreview")
        self .preview .setReadOnly (True )
        self .preview .setPlaceholderText (
        "准备完成后，这里会显示来源、文件哈希、安装目录和候选启动入口。"
        )
        lay .addWidget (self .preview ,1 )

        actions =QHBoxLayout ()
        cancel =QPushButton ("关闭")
        cancel .setObjectName ("secondaryAction")
        cancel .clicked .connect (self .cancel_and_close )
        actions .addWidget (cancel )
        actions .addStretch ()
        self .install_button =QPushButton ("确认安装")
        self .install_button .setObjectName ("secondaryAction")
        self .install_button .setEnabled (False )
        self .install_button .clicked .connect (self .commit_install )
        self .analyze_button =QPushButton ("准备安装计划  →")
        self .analyze_button .setObjectName ("aiPrimaryAction")
        self .analyze_button .clicked .connect (self .build_preview )
        actions .addWidget (self .install_button )
        actions .addWidget (self .analyze_button )
        lay .addLayout (actions )

    def browse_archive (self ):
        path ,_ =QFileDialog .getOpenFileName (
        self ,"选择安装包","",
        "压缩包 (*.zip *.tar.gz *.tgz);;所有文件 (*)"
        )
        if path :
            self .source .setPlainText (path )

    def build_preview (self ):
        source =self .source .toPlainText ().strip ()
        try :
            plan =self .engine .create_plan (
            source ,self .category .currentText ()
            )
        except InstallError as exc :
            self .plan .setText (str (exc ))
            return
        self .cleanup_prepared ()
        self .set_busy (True )
        self .plan .setText ("正在启动隔离准备任务…")
        self .preview .clear ()
        self .candidate .clear ()
        self .prepare_thread =QThread (self )
        self .prepare_worker =_InstallPrepareWorker (self .engine ,plan )
        self .prepare_worker .moveToThread (self .prepare_thread )
        self .prepare_thread .started .connect (self .prepare_worker .run )
        self .prepare_worker .progress .connect (self .plan .setText )
        self .prepare_worker .completed .connect (self .on_prepared )
        self .prepare_worker .failed .connect (self .on_prepare_failed )
        self .prepare_worker .completed .connect (self .prepare_thread .quit )
        self .prepare_worker .failed .connect (self .prepare_thread .quit )
        self .prepare_thread .finished .connect (self .on_prepare_thread_finished )
        self .prepare_thread .finished .connect (self .prepare_worker .deleteLater )
        self .prepare_thread .finished .connect (self .prepare_thread .deleteLater )
        self .prepare_thread .start ()

    def on_prepare_thread_finished (self ):
        self .prepare_thread =None
        self .prepare_worker =None

    def on_prepared (self ,plan ):
        self .prepared_plan =plan
        self .scope_cache ={}
        self .install_name .setText (plan .name )
        if plan.recommended_category in [self.category.itemText(i) for i in range(self.category.count())]:
            self.category.setCurrentText(plan.recommended_category)
        self .candidate .clear ()
        for item in plan .candidates :
            self .candidate .addItem (
            f"{item.relative_path}  ·  {item.tool_type}  ·  评分 {item.score}",
            item
            )
        self .candidate .setEnabled (True )
        self .install_button .setEnabled (True )
        self .plan .setText (
        f"准备完成 · 发现 {len(plan.candidates)} 个候选入口 · "
        "尚未写入工具箱"
        )
        self .set_busy (False )
        self .update_preview ()

    def on_prepare_failed (self ,message ):
        self .prepared_plan =None
        self .plan .setText (f"准备失败：{message}")
        self .set_busy (False )

    def on_candidate_changed (self ,_index =None ):
        candidate =self .candidate .currentData ()
        if candidate is not None :
            self .install_type .setCurrentText (candidate .tool_type )
        self .update_preview ()

    def update_preview (self ,_index =None ):
        plan =self .prepared_plan
        candidate =self .candidate .currentData ()
        if plan is None or candidate is None :
            return
        reasons ="；".join (candidate .reasons )
        warnings ="\n".join (f"• {item}"for item in plan .warnings )
        scope =self .install_scope .currentData ()or"full"
        cache_key =(candidate .relative_path ,scope )
        if cache_key not in self .scope_cache :
            self .scope_cache [cache_key ]=self .engine .scope_stats (
            plan ,candidate ,scope
            )
        install_files ,install_size =self .scope_cache [cache_key ]
        self .scope_size .setText (
        f"{install_files:,} 文件 · {self._format_bytes(install_size)}"
        )
        self .preview .setPlainText (
        f"工具名称：{self.install_name.text().strip() or plan.name}\n"
        f"目标分类：{self.category.currentText()}\n"
        f"来源：{plan.resolved_url}\n"
        f"下载大小：{plan.download_size / 1024 / 1024:.2f} MiB\n"
        f"SHA256：{plan.sha256}\n"
        f"安装目录：tools/ai_installed/{plan.destination_name}\n\n"
        f"安装范围：{self.install_scope.currentText()}\n"
        f"预计写入：{install_files:,} 个文件 / {self._format_bytes(install_size)}\n\n"
        f"启动入口：{candidate.relative_path}\n"
        f"工具类型：{self.install_type.currentText()}\n"
        f"建议命令：{self.engine.command_for_candidate(candidate)}\n"
        f"建议分类：{plan.recommended_category}\n"
        f"推断依据：{reasons}\n\n"
        f"安全提示：\n{warnings}"
        )

    def commit_install (self ):
        plan =self .prepared_plan
        candidate =self .candidate .currentData ()
        if plan is None or candidate is None :
            return
        final_name =self .install_name .text ().strip ()
        if not final_name :
            QMessageBox .warning (self ,"安装失败","工具名称不能为空。")
            return
        candidate .tool_type =self .install_type .currentText ()
        scope =self .install_scope .currentData ()or"full"
        answer =QMessageBox .question (
        self ,"确认写入工具箱",
        f"即将安装“{final_name}”\n\n"
        f"入口：{candidate.relative_path}\n"
        f"类型：{self.install_type.currentText()}\n"
        f"分类：{self.category.currentText()}\n"
        f"范围：{self.install_scope.currentText()}\n"
        f"预计空间：{self.scope_size.text()}\n"
        f"SHA256：{plan.sha256}\n\n"
        "安装后不会自动运行工具。是否继续？",
        QMessageBox .StandardButton .Yes |QMessageBox .StandardButton .No
        )
        if answer !=QMessageBox .StandardButton .Yes :
            return
        try :
            self .engine .commit (
            plan ,candidate ,
            name =final_name ,
            category =self .category .currentText (),
            scope =scope
            )
        except InstallError as exc :
            QMessageBox .warning (self ,"安装失败",str (exc ))
            return
        self .prepared_plan =None
        QMessageBox .information (
        self ,"安装完成",
        "工具文件与卡片已经写入 OnlyTools。\n"
        "OnlyTools 没有自动运行该工具。"
        )
        self .accept ()

    def set_busy (self ,busy ):
        self .analyze_button .setEnabled (not busy )
        self .source .setEnabled (not busy )
        self .category .setEnabled (not busy )
        if busy :
            self .install_button .setEnabled (False )

    @staticmethod
    def _format_bytes (size ):
        value =float (size or 0 )
        for unit in ("B","KiB","MiB","GiB","TiB"):
            if value <1024 or unit =="TiB":
                return f"{value:.1f} {unit}"
            value /=1024

    def cleanup_prepared (self ):
        if self .prepared_plan is not None :
            self .engine .cleanup (self .prepared_plan )
        self .prepared_plan =None

    def cancel_and_close (self ):
        if self .prepare_thread is not None and self .prepare_thread .isRunning ():
            QMessageBox .information (
            self ,"正在准备","请等待当前下载或解压任务结束后再关闭。"
            )
            return
        self .cleanup_prepared ()
        self .reject ()

    def closeEvent (self ,event ):
        if self .prepare_thread is not None and self .prepare_thread .isRunning ():
            event .ignore ()
            return
        self .cleanup_prepared ()
        super ().closeEvent (event )

class AIInstalledDialog (QDialog ):
    def __init__ (self ,repository ,parent =None ):
        super ().__init__ (parent )
        root =os .path .dirname (os .path .abspath (__file__))
        self .manager =AIInstallManager (root ,repository )
        self .changed =False
        self .setWindowTitle ("OnlyTools · AI 资产台账")
        self .setObjectName ("aiAssetDialog")
        self .resize (920 ,620 )

        main =QVBoxLayout (self )
        main .setContentsMargins (26 ,22 ,26 ,22 )
        main .setSpacing (14 )

        eyebrow =QLabel ("智能资产台账")
        eyebrow .setObjectName ("aiEyebrow")
        main .addWidget (eyebrow )
        title =QLabel ("AI 已安装")
        title .setObjectName ("aiTitle")
        main .addWidget (title )
        self .summary =QLabel ()
        self .summary .setObjectName ("assetSummary")
        main .addWidget (self .summary )

        body =QHBoxLayout ()
        body .setSpacing (14 )
        self .asset_list =QListWidget ()
        self .asset_list .setObjectName ("assetList")
        self .asset_list .setMinimumWidth (330 )
        self .asset_list .currentItemChanged .connect (self .show_asset )
        body .addWidget (self .asset_list ,2 )

        detail_box =QVBoxLayout ()
        self .asset_name =QLabel ("选择一项资产")
        self .asset_name .setObjectName ("assetName")
        detail_box .addWidget (self .asset_name )
        self .asset_status =QLabel ("")
        self .asset_status .setObjectName ("assetStatus")
        detail_box .addWidget (self .asset_status )
        self .asset_detail =QPlainTextEdit ()
        self .asset_detail .setObjectName ("assetDetail")
        self .asset_detail .setReadOnly (True )
        detail_box .addWidget (self .asset_detail ,1 )

        detail_actions =QHBoxLayout ()
        self .open_button =QPushButton ("打开目录")
        self .open_button .setObjectName ("secondaryAction")
        self .open_button .clicked .connect (self .open_folder )
        self .repair_button =QPushButton ("修复元数据")
        self .repair_button .setObjectName ("secondaryAction")
        self .repair_button .clicked .connect (self .repair_asset )
        self .remove_button =QPushButton ("安全卸载")
        self .remove_button .setObjectName ("dangerAction")
        self .remove_button .clicked .connect (self .uninstall_asset )
        detail_actions .addWidget (self .open_button )
        detail_actions .addWidget (self .repair_button )
        detail_actions .addStretch ()
        detail_actions .addWidget (self .remove_button )
        detail_box .addLayout (detail_actions )
        body .addLayout (detail_box ,3 )
        main .addLayout (body ,1 )

        footer =QHBoxLayout ()
        refresh =QPushButton ("重新扫描")
        refresh .setObjectName ("secondaryAction")
        refresh .clicked .connect (self .refresh_assets )
        close =QPushButton ("完成")
        close .setObjectName ("aiPrimaryAction")
        close .clicked .connect (self .accept )
        footer .addWidget (refresh )
        footer .addStretch ()
        footer .addWidget (close )
        main .addLayout (footer )
        self .refresh_assets ()

    def refresh_assets (self ):
        self .asset_list .clear ()
        try :
            assets =self .manager .list_assets ()
        except Exception as exc :
            QMessageBox .warning (self ,"读取失败",str (exc ))
            assets =[]
        total_size =sum (item .size for item in assets )
        healthy =sum (item .status =="healthy"for item in assets )
        self .summary .setText (
        f"{len(assets)} 项资产  ·  {healthy} 项就绪  ·  "
        f"占用 {AIInstallDialog._format_bytes(total_size)}"
        )
        symbols ={
        "healthy":"●","missing":"○","broken":"!","unsafe":"×"
        }
        for asset in assets :
            name =str (asset .tool .get ("name","未命名工具"))
            item =QListWidgetItem (
            f"{symbols.get(asset.status,'○')}  {name}\n"
            f"    {asset.status_text}  ·  "
            f"{AIInstallDialog._format_bytes(asset.size)}"
            )
            item .setData (Qt .ItemDataRole .UserRole ,asset )
            self .asset_list .addItem (item )
        if self .asset_list .count ():
            self .asset_list .setCurrentRow (0 )
        else :
            self .asset_name .setText ("还没有 AI 安装资产")
            self .asset_status .setText (
            "通过首页“AI 安装”导入的工具会出现在这里。"
            )
            self .asset_detail .clear ()
            self .set_actions_enabled (False )

    def current_asset (self ):
        item =self .asset_list .currentItem ()
        return item .data (Qt .ItemDataRole .UserRole )if item else None

    def show_asset (self ,current ,_previous =None ):
        asset =(
        current .data (Qt .ItemDataRole .UserRole )if current else None
        )
        if asset is None :
            self .set_actions_enabled (False )
            return
        tool =asset .tool
        self .asset_name .setText (str (tool .get ("name","未命名工具")))
        self .asset_status .setText (
        f"{asset.status_text}  /  {tool.get('category','未分类')}"
        )
        source =str (tool .get ("install_source","未知来源"))
        installed_at =str (tool .get ("installed_at","尚未记录"))
        installed_at =self .format_datetime (installed_at )
        scope =str (tool .get ("install_scope","full"))
        status_colors ={
        "healthy":"#20C997","missing":"#FF8A80",
        "broken":"#FFB454","unsafe":"#FF8A80"
        }
        self .asset_status .setStyleSheet (
        f"color: {status_colors.get(asset.status,'#AAB2B7')};"
        )
        self .asset_detail .setPlainText (
        f"启动入口\n{asset.entry or '无法定位'}\n\n"
        f"安装目录\n{asset.root or '不在安全管理区'}\n\n"
        f"安装范围\n{'仅入口目录' if scope == 'entry_dir' else '完整安装包'}\n\n"
        f"文件与空间\n{asset.file_count:,} 个文件 / "
        f"{AIInstallDialog._format_bytes(asset.size)}\n\n"
        f"安装时间\n{installed_at}\n\n"
        f"来源\n{source}\n\n"
        f"SHA256\n{tool.get('install_sha256','尚未记录')}"
        )
        self .set_actions_enabled (True )
        self .open_button .setEnabled (
        asset .root is not None and asset .root .exists ()
        )
        self .remove_button .setText (
        "移除失效卡片"if asset .status =="missing"else"安全卸载"
        )

    def set_actions_enabled (self ,enabled ):
        self .open_button .setEnabled (enabled )
        self .repair_button .setEnabled (enabled )
        self .remove_button .setEnabled (enabled )

    def open_folder (self ):
        asset =self .current_asset ()
        if asset and asset .root and asset .root .exists ():
            os .startfile (str (asset .root ))

    def repair_asset (self ):
        asset =self .current_asset ()
        if asset is None :
            return
        key =str (asset .tool .get ("_tool_id")or asset .tool .get ("name"))
        try :
            self .manager .repair_metadata (key )
        except InstallError as exc :
            QMessageBox .warning (self ,"无法修复",str (exc ))
            return
        self .changed =True
        self .refresh_assets ()
        QMessageBox .information (self ,"修复完成","安装元数据已重新计算。")

    def uninstall_asset (self ):
        asset =self .current_asset ()
        if asset is None :
            return
        name =str (asset .tool .get ("name",""))
        key =str (asset .tool .get ("_tool_id")or name )
        if asset .status =="missing":
            message =f"“{name}”的安装目录已经不存在。\n是否只移除失效卡片？"
        else :
            message =(
            f"将永久移除“{name}”及其工具卡片。\n\n"
            f"{asset.file_count:,} 个文件 · "
            f"{AIInstallDialog._format_bytes(asset.size)}\n"
            f"目录：{asset.root}\n\n"
            "卸载不会运行该工具，确认继续？"
            )
        answer =QMessageBox .warning (
        self ,"确认安全卸载",message ,
        QMessageBox .StandardButton .Yes |QMessageBox .StandardButton .No,
        QMessageBox .StandardButton .No
        )
        if answer !=QMessageBox .StandardButton .Yes :
            return
        try :
            if asset .status =="missing":
                self .manager .remove_missing_card (key )
            else :
                result =self .manager .uninstall (key )
                if result .residual_path :
                    QMessageBox .warning (
                    self ,"卸载完成但有残留",
                    f"卡片已移除，残留位于：{result.residual_path}"
                    )
        except InstallError as exc :
            QMessageBox .warning (self ,"卸载失败",str (exc ))
            return
        self .changed =True
        self .refresh_assets ()

    @staticmethod
    def format_datetime (value ):
        text =str (value or "").strip ()
        if not text :
            return "尚未记录"
        try :
            parsed =datetime .fromisoformat (text .replace ("Z","+00:00"))
            return parsed .astimezone ().strftime ("%Y-%m-%d %H:%M")
        except ValueError :
            return text


class HealthCenterDialog (QDialog ):
    settings_requested =pyqtSignal ()

    def __init__ (self ,root ,repository ,parent =None ):
        super ().__init__ (parent )
        self .center =HealthCenter (root ,repository )
        self .report =None
        self .setWindowTitle ("OnlyTools · 工具健康中心")
        self .setObjectName ("healthCenterDialog")
        self .resize (940 ,620 )

        main =QVBoxLayout (self )
        main .setContentsMargins (26 ,22 ,26 ,22 )
        main .setSpacing (14 )
        eyebrow =QLabel ("系统诊断")
        eyebrow .setObjectName ("aiEyebrow")
        main .addWidget (eyebrow )
        title =QLabel ("工具健康中心")
        title .setObjectName ("aiTitle")
        main .addWidget (title )

        summary_row =QHBoxLayout ()
        summary_row .setSpacing (8 )
        self .summary_labels ={}
        for key ,caption in (
        ("critical","严重"),("warning","警告"),("info","提示"),("tools","工具")
        ):
            label =QLabel ()
            label .setObjectName ("healthMetric")
            label .setProperty ("severity",key )
            summary_row .addWidget (label )
            self .summary_labels [key ]=(label ,caption )
        summary_row .addStretch ()
        self .scan_time =QLabel ()
        self .scan_time .setObjectName ("healthScanTime")
        summary_row .addWidget (self .scan_time )
        main .addLayout (summary_row )

        body =QHBoxLayout ()
        body .setSpacing (14 )
        self .issue_list =QListWidget ()
        self .issue_list .setObjectName ("healthIssueList")
        self .issue_list .setMinimumWidth (360 )
        self .issue_list .currentItemChanged .connect (self .show_issue )
        body .addWidget (self .issue_list ,2 )

        detail_box =QVBoxLayout ()
        self .issue_title =QLabel ("正在扫描…")
        self .issue_title .setObjectName ("healthIssueTitle")
        self .issue_title .setWordWrap (True )
        detail_box .addWidget (self .issue_title )
        self .issue_area =QLabel ()
        self .issue_area .setObjectName ("healthIssueArea")
        detail_box .addWidget (self .issue_area )
        self .issue_detail =QPlainTextEdit ()
        self .issue_detail .setObjectName ("healthIssueDetail")
        self .issue_detail .setReadOnly (True )
        detail_box .addWidget (self .issue_detail ,1 )
        self .suggestion =QLabel ()
        self .suggestion .setObjectName ("healthSuggestion")
        self .suggestion .setWordWrap (True )
        detail_box .addWidget (self .suggestion )

        issue_actions =QHBoxLayout ()
        self .settings_button =QPushButton ("打开设置")
        self .settings_button .setObjectName ("secondaryAction")
        self .settings_button .clicked .connect (self .request_settings )
        self .fix_button =QPushButton ("安全修复")
        self .fix_button .setObjectName ("aiPrimaryAction")
        self .fix_button .clicked .connect (self .fix_current )
        issue_actions .addWidget (self .settings_button )
        issue_actions .addStretch ()
        issue_actions .addWidget (self .fix_button )
        detail_box .addLayout (issue_actions )
        body .addLayout (detail_box ,3 )
        main .addLayout (body ,1 )

        footer =QHBoxLayout ()
        refresh =QPushButton ("重新扫描")
        refresh .setObjectName ("secondaryAction")
        refresh .clicked .connect (self .refresh_report )
        close =QPushButton ("完成")
        close .setObjectName ("aiPrimaryAction")
        close .clicked .connect (self .accept )
        footer .addWidget (refresh )
        footer .addStretch ()
        footer .addWidget (close )
        main .addLayout (footer )
        self .refresh_report ()

    def refresh_report (self ):
        self .issue_list .clear ()
        try :
            self .report =self .center .scan ()
        except Exception as exc :
            QMessageBox .warning (self ,"扫描失败",str (exc ))
            return
        counts =self .report .counts
        for key ,(label ,caption )in self .summary_labels .items ():
            value =self .report .tool_count if key =="tools"else counts .get (key ,0 )
            label .setText (f"{caption}  {value}")
        stamp =datetime .fromtimestamp (
        self .report .scanned_at
        ).strftime ("%H:%M:%S")
        self .scan_time .setText (f"只读扫描 · {stamp}")
        symbols ={"critical":"×","warning":"!","info":"i"}
        colors ={
        "critical":"#FF6B6B","warning":"#FFB454","info":"#7EA6C9"
        }
        for issue in self .report .issues :
            item =QListWidgetItem (
            f"{symbols.get(issue.severity,'·')}  {issue.title}\n"
            f"    {issue.area}  ·  "
            f"{'可安全修复' if issue.fix_action else '需人工确认'}"
            )
            item .setData (Qt .ItemDataRole .UserRole ,issue )
            item .setForeground (QColor (colors .get (issue .severity ,"#C8CED1")))
            self .issue_list .addItem (item )
        if self .issue_list .count ():
            self .issue_list .setCurrentRow (0 )
        else :
            self .issue_title .setText ("系统状态正常")
            self .issue_area .setText ("未发现严重、警告或提示项")
            self .issue_detail .setPlainText (
            f"已检查 {self.report.tool_count} 个工具及本地运行环境。"
            )
            self .suggestion .setText ("建议在新增工具或调整环境后重新扫描。")
            self .fix_button .setEnabled (False )
            self .settings_button .setEnabled (False )

    def current_issue (self ):
        item =self .issue_list .currentItem ()
        return item .data (Qt .ItemDataRole .UserRole )if item else None

    def show_issue (self ,current ,_previous =None ):
        issue =current .data (Qt .ItemDataRole .UserRole )if current else None
        if issue is None :
            return
        labels ={"critical":"严重","warning":"警告","info":"提示"}
        self .issue_title .setText (issue .title )
        self .issue_area .setText (
        f"{labels.get(issue.severity,'诊断')}  /  {issue.area}"
        )
        self .issue_detail .setPlainText (issue .detail )
        self .suggestion .setText (f"建议：{issue.suggestion}")
        self .fix_button .setEnabled (bool (issue .fix_action ))
        self .settings_button .setEnabled (issue .area =="运行环境")

    def fix_current (self ):
        issue =self .current_issue ()
        if issue is None or not issue .fix_action :
            return
        answer =QMessageBox .question (
        self ,"确认安全修复",
        f"仅执行：{issue.title}\n\n{issue.suggestion}\n\n确认继续？",
        QMessageBox .StandardButton .Yes |QMessageBox .StandardButton .No,
        QMessageBox .StandardButton .No
        )
        if answer !=QMessageBox .StandardButton .Yes :
            return
        try :
            message =self .center .apply_fix (issue )
        except InstallError as exc :
            QMessageBox .warning (self ,"无法修复",str (exc ))
            return
        QMessageBox .information (self ,"修复完成",message )
        self .refresh_report ()

    def request_settings (self ):
        self .accept ()
        self .settings_requested .emit ()


class ToolDialog (QDialog ):
    def __init__ (self ,categories ,tool_data =None ,parent =None ):
        super ().__init__ (parent )
        self .categories =categories 
        self .tool_data =tool_data 
        self .shortcut_key =""
        self .init_ui ()
        self .setModal (True )

    def init_ui (self ):
        self .setWindowFlag (Qt .WindowType .FramelessWindowHint )
        self .setObjectName ("toolDialog")
        main_lay =QVBoxLayout (self )
        main_lay .setContentsMargins (0 ,0 ,0 ,0 )
        main_lay .setSpacing (0 )

        self .title_bar =TitleBar (self )
        if not self .tool_data :
            self .title_bar .title_label .setText ("添加工具")
        else :
            self .title_bar .title_label .setText ("编辑工具")
        try :
            self .title_bar .perf_label .hide ()
        except Exception :
            pass 
        main_lay .addWidget (self .title_bar )

        content =QWidget ()
        try :

            if SETTINGS .get ("theme")=="red_blue_glass":
                content .setStyleSheet ("background: transparent;")
        except Exception :
            pass 
        lay =QVBoxLayout (content )
        lay .setSpacing (10 )
        lay .setContentsMargins (10 ,10 ,10 ,10 )

        lb_name =QLabel ("工具名称:")
        lay .addWidget (lb_name )
        self .ed_name =QLineEdit ()
        if self .tool_data :
            self .ed_name .setText (self .tool_data ['name'])
        lay .addWidget (self .ed_name )

        lb_type =QLabel ("工具类型:")
        lay .addWidget (lb_type )
        self .cb_type =QComboBox ()
        self .refresh_type_choices ()
        if self .tool_data :
            self .cb_type .setCurrentText (self .tool_data ['type'])
        self .cb_type .currentTextChanged .connect (self .on_type_changed )
        lay .addWidget (self .cb_type )

        lb_path =QLabel ("工具路径:")
        lay .addWidget (lb_path )
        hpath =QHBoxLayout ()
        self .ed_path =QLineEdit ()
        if self .tool_data :
            self .ed_path .setText (self .tool_data .get ("path",""))
        hpath .addWidget (self .ed_path )
        self .btn_browse =QPushButton ("浏览")
        self .btn_browse .setObjectName ("noHoverBtn")
        self .btn_browse .clicked .connect (self .browse_file )
        hpath .addWidget (self .btn_browse )
        lay .addLayout (hpath )

        self .lb_url =QLabel ("网页地址:")
        lay .addWidget (self .lb_url )
        self .ed_url =QLineEdit ()
        if self .tool_data :
            self .ed_url .setText (self .tool_data .get ("url",""))
        lay .addWidget (self .ed_url )
        self .lb_url .hide ()
        self .ed_url .hide ()

        lb_cat =QLabel ("工具分类:")
        lay .addWidget (lb_cat )
        self .cb_cat =QComboBox ()
        self .cb_cat .setEditable (True )
        filtered_categories =[cat for cat in self .categories if cat not in ("最近启动","我的收藏")]
        self .cb_cat .addItems (sorted (filtered_categories ))
        if self .tool_data :
            self .cb_cat .setCurrentText (self .tool_data ['category'])
        lay .addWidget (self .cb_cat )

        lb_params =QLabel ("启动参数:")
        lay .addWidget (lb_params )
        self .ed_params =QLineEdit ()
        if self .tool_data :
            self .ed_params .setText (self .tool_data .get ("params",""))
        lay .addWidget (self .ed_params )

        lb_desc =QLabel ("工具描述:")
        lay .addWidget (lb_desc )
        self .ed_desc =QLineEdit ()
        if self .tool_data :
            self .ed_desc .setText (self .tool_data .get ("description",""))
        lay .addWidget (self .ed_desc )

        lb_tags =QLabel ("标签 (最多3个, 每个≤10字符, 英文逗号分隔):")
        lay .addWidget (lb_tags )
        self .ed_tags =QLineEdit ()
        self .ed_tags .setPlaceholderText ("如：内网, 提权, webshell")
        if self .tool_data and self .tool_data .get ("tags"):
            self .ed_tags .setText (", ".join (self .tool_data .get ("tags",[])[:3 ]))
        lay .addWidget (self .ed_tags )
        lab_tip =QLabel ("多个标签请用英文逗号 , 分隔；每个标签最多10字符，最多3个标签")
        lab_tip .setStyleSheet ("color: #888; font-size: 11px; padding-left:3px;")
        lay .addWidget (lab_tip )

        lb_weight =QLabel ("显示权重(0-10):")
        lay .addWidget (lb_weight )
        self .cb_weight =QComboBox ()
        self .cb_weight .addItems ([str (i )for i in range (11 )])
        if self .tool_data :
            self .cb_weight .setCurrentText (str (self .tool_data .get ("weight",0 )))
        lay .addWidget (self .cb_weight )

        lb_short =QLabel ("快捷键:")
        lay .addWidget (lb_short )
        hshort =QHBoxLayout ()
        self .ed_shortcut =QLineEdit ()
        self .ed_shortcut .setPlaceholderText ("按下组合键或手动输入")
        if self .tool_data and hasattr (self .parent (),"tool_shortcuts"):
            exist =self .parent ().tool_shortcuts .get (self .tool_data ['name'],"")
            if exist :
                self .ed_shortcut .setText (exist )
                self .shortcut_key =exist 
        btn_clear =QPushButton ("清除")
        btn_clear .setObjectName ("noHoverBtn")
        btn_clear .clicked .connect (self .clear_short )
        hshort .addWidget (self .ed_shortcut )
        hshort .addWidget (btn_clear )
        lay .addLayout (hshort )

        hbtn =QHBoxLayout ()
        self .btn_save =QPushButton ("保存")
        self .btn_save .setObjectName ("noHoverBtn")
        self .btn_save .clicked .connect (self ._on_save_clicked )
        self .btn_cancel =QPushButton ("取消")
        self .btn_cancel .setObjectName ("noHoverBtn")
        self .btn_cancel .clicked .connect (self .reject )
        hbtn .addWidget (self .btn_save )
        hbtn .addWidget (self .btn_cancel )
        lay .addLayout (hbtn )

        main_lay .addWidget (content )
        self .setMinimumWidth (500 )

        self .on_type_changed (self .cb_type .currentText ())

    def refresh_type_choices (self ):
        self .cb_type .clear ()
        base =list (TOOL_TYPES )

        try :
            cli_py =SETTINGS .get ("cli_python_interpreters",[])or []
            cli_java =SETTINGS .get ("cli_java_interpreters",[])or []

            py_names =[]
            for item in cli_py :
                if not isinstance (item ,dict ):
                    continue 
                nm =str (item .get ("name","")).strip ()
                p =str (item .get ("path","")).strip ()
                if nm and p :
                    py_names .append (nm )

            java_names =[]
            for item in cli_java :
                if not isinstance (item ,dict ):
                    continue 
                nm =str (item .get ("name","")).strip ()
                p =str (item .get ("path","")).strip ()
                if nm and p :
                    java_names .append (nm )

            py_names =sorted (set (py_names ))
            java_names =sorted (set (java_names ))

            extra =[f"Python({nm})"for nm in py_names ]+[f"Java({nm})"for nm in java_names ]
            self .cb_type .addItems (base +extra )
        except Exception :
            self .cb_type .addItems (base )

    def on_type_changed (self ,t ):
        is_web =(t =="网页")
        self .lb_url .setVisible (is_web )
        self .ed_url .setVisible (is_web )
        self .ed_path .setVisible (not is_web )
        self .btn_browse .setVisible (not is_web )
        self .ed_params .setVisible (not is_web )

    def browse_file (self ):
        fi ,_ =QFileDialog .getOpenFileName (self ,"选择工具文件")
        if fi :
            self .ed_path .setText (fi )

    def clear_short (self ):
        self .ed_shortcut .clear ()
        self .shortcut_key =""
        if self .tool_data and hasattr (self .parent (),"tool_shortcuts"):
            nm =self .tool_data ['name']
            if nm in self .parent ().tool_shortcuts :
                del self .parent ().tool_shortcuts [nm ]
                sets =QSettings (SHORTCUTS_FILE ,QSettings .Format .IniFormat )
                sets .remove (f"shortcuts/{nm}")
                sets .sync ()
                self .parent ().init_shortcuts ()

    def keyPressEvent (self ,e ):
        if self .ed_shortcut .hasFocus ():
            mods =[]
            if e .modifiers ()&Qt .KeyboardModifier .ControlModifier :
                mods .append ("Ctrl")
            if e .modifiers ()&Qt .KeyboardModifier .AltModifier :
                mods .append ("Alt")
            if e .modifiers ()&Qt .KeyboardModifier .ShiftModifier :
                mods .append ("Shift")
            if e .key ()in (Qt .Key .Key_Control ,Qt .Key .Key_Alt ,Qt .Key .Key_Shift ):
                return 
            keystr =QKeySequence (e .key ()).toString ()
            if not keystr :
                return 
            final ="+".join (mods +[keystr ])
            forbidden =final .strip ().lower ().replace (' ','')
            if forbidden in FORBIDDEN_HOTKEYS :
                QMessageBox .warning (self ,"快捷键冲突","此快捷键为系统常用快捷键，禁止使用")
                self .ed_shortcut .clear ()
                return 
            if self .check_conflict (final ):
                QMessageBox .warning (self ,"快捷键冲突","此快捷键已被其它工具占用")
                self .ed_shortcut .clear ()
                return 
            self .ed_shortcut .setText (final )
            self .shortcut_key =final 
            if self .tool_data :
                sets =QSettings (SHORTCUTS_FILE ,QSettings .Format .IniFormat )
                sets .setValue (f"shortcuts/{self.tool_data['name']}",final )
                sets .sync ()
                if hasattr (self .parent (),"tool_shortcuts"):
                    self .parent ().tool_shortcuts [self .tool_data ['name']]=final 
                    self .parent ().init_shortcuts ()

        else :
            super ().keyPressEvent (e )

    def check_conflict (self ,newval ):
        if not hasattr (self .parent (),"tool_shortcuts"):
            return False 
        curr =self .tool_data ['name']if self .tool_data else None 
        for nm ,val in self .parent ().tool_shortcuts .items ():
            if val ==newval and nm !=curr :
                return True 
        return False 

    def _on_save_clicked (self ):
        tags_str =self .ed_tags .text ().strip ()
        tags =[t .strip ()for t in tags_str .split (",")if t .strip ()]
        if len (tags )>3 :
            QMessageBox .warning (self ,"标签数量超限","最多只能填写3个标签！")
            return 
        long_tags =[t for t in tags if len (t )>10 ]
        if long_tags :
            QMessageBox .warning (self ,"标签超长","每个标签最多10个字符！")
            return 
        val =self .ed_shortcut .text ().strip ()
        forbidden =val .lower ().replace (' ','')
        if forbidden and forbidden in FORBIDDEN_HOTKEYS :
            QMessageBox .warning (self ,"快捷键冲突","此快捷键为系统常用快捷键，禁止使用")
            return 
        if val and self .check_conflict (val ):
            QMessageBox .warning (self ,"快捷键冲突","此快捷键已被其它工具占用")
            return 
        self .accept ()

    def get_tool_data (self ):
        data ={
        key :self .tool_data [key ]
        for key in ("origin","official_url","usage_notes","command_examples","install_source")
        if self .tool_data and key in self .tool_data
        }
        data ['name']=self .ed_name .text ().strip ()
        data ['category']=self .cb_cat .currentText ().strip ()
        data ['type']=self .cb_type .currentText ()

        data ['description']=self .ed_desc .text ().strip ()
        data ['weight']=int (self .cb_weight .currentText ())

        tags_str =self .ed_tags .text ().strip ()
        tags =[t .strip ()for t in tags_str .split (",")if t .strip ()]
        tags =tags [:3 ]
        tags =[t [:10 ]for t in tags ]
        data ['tags']=tags 

        if data ['type']=="网页":
            data ['url']=self .ed_url .text ().strip ()
            data ['path']=""
            data ['params']=""
        else :
            data ['path']=self .ed_path .text ().strip ()
            data ['params']=self .ed_params .text ().strip ()
            data ['url']=""

        data ['custom_interpreter_name']=""
        data ['custom_interpreter_type']=""

        try :
            tt =str (data .get ('type','')or '')
            if tt .startswith ("Python(")and tt .endswith (")"):
                data ['custom_interpreter_type']="python"
                data ['custom_interpreter_name']=tt [7 :-1 ]
            elif tt .startswith ("Java(")and tt .endswith (")"):
                data ['custom_interpreter_type']="java"
                data ['custom_interpreter_name']=tt [5 :-1 ]
        except Exception :
            pass 

        if hasattr (self .parent (),"tool_shortcuts"):
            if self .tool_data and self .tool_data ['name']in self .parent ().tool_shortcuts :
                if (not self .shortcut_key )or (self .tool_data ['name']!=data ['name']):
                    if self .tool_data ['name']in self .parent ().tool_shortcuts :
                        del self .parent ().tool_shortcuts [self .tool_data ['name']]
                    self .parent ().init_shortcuts ()
            if self .shortcut_key :
                self .parent ().tool_shortcuts [data ['name']]=self .shortcut_key 

        return data 

class SettingsDialog (QDialog ):
    settings_changed =pyqtSignal (dict )

    def __init__ (self ,parent =None ,initial_tab =0 ):
        super ().__init__ (parent )
        self .mcp_manager =McpManager (Path (__file__ ).resolve ().parent )
        self .mcp_test_thread =None
        self .mcp_test_worker =None
        self .init_ui ()
        if 0 <= int (initial_tab ) < self .tab_widget .count ():
            self .tab_widget .setCurrentIndex (int (initial_tab ))

    def init_ui (self ):
        self .setWindowFlag (Qt .WindowType .FramelessWindowHint )
        self .setObjectName ("settingsDialog")
        ml =QVBoxLayout (self )
        ml .setContentsMargins (0 ,0 ,0 ,0 )
        ml .setSpacing (0 )

        self .title_bar =TitleBar (self )
        self .title_bar .title_label .setText ("设置")
        try :
            self .title_bar .perf_label .hide ()
        except Exception :
            pass
        ml .addWidget (self .title_bar )

        content =QWidget ()
        try :
            if SETTINGS .get ("theme")=="red_blue_glass":
                content .setStyleSheet ("background: transparent;")
        except Exception :
            pass
        outer_lay =QVBoxLayout (content )
        outer_lay .setContentsMargins (10 ,10 ,10 ,10 )
        outer_lay .setSpacing (10 )

        self .tab_widget =QTabWidget ()
        self .tab_widget .setObjectName ("settingsTabWidget")

        self ._build_general_tab ()
        self ._build_theme_tab ()
        self ._build_ai_tab ()
        self ._build_mcp_tab ()
        self ._build_env_tab ()
        self ._build_advanced_tab ()

        outer_lay .addWidget (self .tab_widget )

        hb_btn =QHBoxLayout ()
        btn_reset =QPushButton ("重置")
        btn_reset .setObjectName ("noHoverBtn")
        btn_reset .clicked .connect (self .reset_settings )
        hb_btn .addWidget (btn_reset )
        hb_btn .addStretch ()
        btn_save =QPushButton ("保存")
        btn_save .setObjectName ("noHoverBtn")
        btn_save .clicked .connect (self .save_settings )
        btn_cancel =QPushButton ("取消")
        btn_cancel .setObjectName ("noHoverBtn")
        btn_cancel .clicked .connect (self .reject )
        hb_btn .addWidget (btn_save )
        hb_btn .addWidget (btn_cancel )
        outer_lay .addLayout (hb_btn )

        ml .addWidget (content )
        self .setLayout (ml )
        self .setMinimumSize (720 ,560 )
        self .resize (760 ,640 )

    def _build_general_tab (self ):
        tab =QWidget ()
        lay =QVBoxLayout (tab )
        lay .setSpacing (12 )
        lay .setContentsMargins (10 ,10 ,10 ,10 )

        self .chk_confirm =QCheckBox ("退出时确认对话框")
        self .chk_confirm .setChecked (SETTINGS .get ("confirm_exit",True ))
        lay .addWidget (self .chk_confirm )

        lay .addWidget (QLabel ("退出模式:"))
        self .cb_exit =QComboBox ()
        self .cb_exit .addItems (["每次询问","最小化到托盘","直接退出"])
        cc =SETTINGS .get ("exit_mode","ask")
        if cc =="tray":
            self .cb_exit .setCurrentText ("最小化到托盘")
        elif cc =="quit":
            self .cb_exit .setCurrentText ("直接退出")
        else :
            self .cb_exit .setCurrentText ("每次询问")
        lay .addWidget (self .cb_exit )

        lay .addWidget (QLabel ("工具卡片显示模式:"))
        self .cb_display_mode =QComboBox ()
        self .cb_display_mode .addItems (["scroll(滚动)","paged(分页)"])
        if SETTINGS .get ("display_mode","scroll")=="paged":
            self .cb_display_mode .setCurrentText ("paged(分页)")
        else :
            self .cb_display_mode .setCurrentText ("scroll(滚动)")
        lay .addWidget (self .cb_display_mode )

        lay .addWidget (QLabel (""))
        health_row =QHBoxLayout ()
        health_row .addWidget (QLabel ("工具健康检查:"))
        btn_health =QPushButton ("立即检查")
        btn_health .setObjectName ("noHoverBtn")
        btn_health .clicked .connect (self ._on_health_check )
        health_row .addWidget (btn_health )
        self ._health_result_label =QLabel ("")
        self ._health_result_label .setStyleSheet ("color: #aaa; font-size: 11px;")
        health_row .addWidget (self ._health_result_label )
        health_row .addStretch ()
        lay .addLayout (health_row )

        lay .addStretch ()
        self .tab_widget .addTab (tab ,"常规")

    def _build_theme_tab (self ):
        tab =QWidget ()
        lay =QVBoxLayout (tab )
        lay .setSpacing (12 )
        lay .setContentsMargins (10 ,10 ,10 ,10 )

        lay .addWidget (QLabel ("主题:"))
        self .cb_theme =QComboBox ()
        self .cb_theme .addItems ([
        "OnlyTools","清爽","深色","浅色","护眼","粉色","蓝色","cyberpunk",
        "红蓝渐变","钛银金属","砂岩暖灰","自定义背景"
        ])
        theme_map ={
        "onlytools":"OnlyTools","dark":"深色","light":"浅色","eye_care":"护眼","pink":"粉色",
        "blue":"蓝色","cyberpunk":"cyberpunk","red_blue_glass":"红蓝渐变",
        "Titanium_silver":"钛银金属","sandstone_gray":"砂岩暖灰",
        "liquid_glass":"清爽","custom_image":"自定义背景"
        }
        now_th =SETTINGS .get ("theme","dark")
        if now_th in theme_map :
            self .cb_theme .setCurrentText (theme_map [now_th ])
        else :
            self .cb_theme .setCurrentText ("深色")
        lay .addWidget (self .cb_theme )

        self .bg_path_widget =QWidget ()
        bg_lay =QHBoxLayout (self .bg_path_widget )
        bg_lay .setContentsMargins (0 ,0 ,0 ,0 )
        bg_lay .setSpacing (5 )
        self .ed_bg_path =QLineEdit (SETTINGS .get ("custom_bg_path",""))
        bg_lay .addWidget (self .ed_bg_path )
        self .btn_browse_bg =QPushButton ("浏览")
        self .btn_browse_bg .setObjectName ("noHoverBtn")
        self .btn_browse_bg .clicked .connect (self .browse_bg_image )
        bg_lay .addWidget (self .btn_browse_bg )
        self .bg_path_widget .hide ()
        lay .addWidget (self .bg_path_widget )

        self .cb_theme .currentTextChanged .connect (self .on_theme_changed )
        self .on_theme_changed (self .cb_theme .currentText ())

        lay .addStretch ()
        self .tab_widget .addTab (tab ,"主题")

    def _build_ai_tab (self ):
        tab =QWidget ()
        scroll = QScrollArea ()
        scroll.setObjectName ("aiSettingsScroll")
        scroll.setWidgetResizable (True )
        content = QWidget ()
        lay =QVBoxLayout (content )
        lay .setSpacing (10 )
        lay .setContentsMargins (10 ,10 ,10 ,10 )
        lay .addWidget (QLabel ("模型供应商配置（API Key 只从环境变量读取）:"))
        self .ai_profiles =normalize_profiles (SETTINGS .get ("ai_profiles",[]))
        self .ai_profile_combo =QComboBox ()
        self .ai_profile_combo .currentIndexChanged .connect (self .on_ai_profile_changed )
        lay .addWidget (self .ai_profile_combo )
        row =QHBoxLayout ()
        add =QPushButton ("新增")
        add .setObjectName ("noHoverBtn")
        add .clicked .connect (self .add_ai_profile )
        remove =QPushButton ("删除")
        remove .setObjectName ("noHoverBtn")
        remove .clicked .connect (self .remove_ai_profile )
        row .addWidget (add )
        row .addWidget (remove )
        row .addStretch ()
        lay .addLayout (row )
        self .ai_name =QLineEdit ()
        self .ai_provider =QComboBox ()
        self .ai_provider .addItem ("自定义兼容接口", "custom")
        self .ai_provider .addItem ("OpenAI", "openai")
        self .ai_provider .addItem ("DeepSeek", "deepseek")
        self .ai_provider .addItem ("Ollama", "ollama")
        self .ai_protocol =QComboBox ()
        self .ai_protocol .addItem ("OpenAI-compatible", "openai_compatible")
        self .ai_protocol .addItem ("Ollama", "ollama")
        self .ai_base_url =QLineEdit ()
        self .ai_model =QLineEdit ()
        self .ai_key_env =QLineEdit ()
        self .ai_key_env .setPlaceholderText ("例如 ONLYTOOLS_LLM_KEY")
        fields =(
        ("配置名称",self .ai_name ),("供应商",self .ai_provider ),
        ("协议",self .ai_protocol ),("API 地址",self .ai_base_url ),
        ("模型名称",self .ai_model ),("API Key 环境变量",self .ai_key_env ),
        )
        for label, widget in fields:
            lay .addWidget (QLabel (label + ":"))
            lay .addWidget (widget )
        self .ai_hint =QLabel (
        "支持任意 OpenAI-compatible 网关；本地 Ollama 通常无需 API Key。"
        )
        self .ai_hint .setObjectName ("settingsHint")
        self .ai_hint .setWordWrap (True )
        lay .addWidget (self .ai_hint )
        lay .addStretch ()
        scroll.setWidget (content )
        self._fix_scroll_viewport (scroll, content)
        outer = QVBoxLayout (tab )
        outer.setContentsMargins (0, 0, 0, 0)
        outer.addWidget (scroll )
        self .refresh_ai_profiles ()
        self .tab_widget .addTab (tab ,"AI 模型")

    def refresh_ai_profiles (self ):
        self .ai_profile_combo .blockSignals (True )
        self .ai_profile_combo .clear ()
        self .ai_profile_combo .addItem ("（不启用模型）", "")
        active =str (SETTINGS .get ("ai_active_profile","") or "")
        for profile in self .ai_profiles :
            self .ai_profile_combo .addItem (
            f"{profile['name']} · {profile['provider']}",profile["id"]
            )
        idx =self .ai_profile_combo .findData (active )
        self .ai_profile_combo .setCurrentIndex (idx if idx >= 0 else 0 )
        self .ai_profile_combo .blockSignals (False )
        self .on_ai_profile_changed (self .ai_profile_combo .currentIndex ())

    def on_ai_profile_changed (self ,index ):
        if not hasattr (self ,"ai_name"):
            return
        profile_id =self .ai_profile_combo .itemData (index )
        profile =next ((p for p in self .ai_profiles if p["id"] == profile_id),None )
        enabled =profile is not None
        for widget in (self .ai_name,self .ai_provider,self .ai_protocol,self .ai_base_url,self .ai_model,self .ai_key_env):
            widget .setEnabled (enabled )
        if not profile:
            for widget in (self .ai_name,self .ai_base_url,self .ai_model,self .ai_key_env):
                widget .clear ()
            return
        self .ai_name .setText (profile["name"])
        self .ai_provider .setCurrentIndex (max (0,self .ai_provider .findData (profile["provider"])))
        self .ai_protocol .setCurrentIndex (max (0,self .ai_protocol .findData (profile["protocol"])))
        self .ai_base_url .setText (profile["base_url"])
        self .ai_model .setText (profile["model"])
        self .ai_key_env .setText (profile["api_key_env"])

    def _capture_ai_profile (self ):
        profile_id =self .ai_profile_combo .currentData ()
        profile =next ((p for p in self .ai_profiles if p["id"] == profile_id),None )
        if profile is None:
            return None
        profile .update ({
        "name":self .ai_name .text ().strip (),
        "provider":self .ai_provider .currentData (),
        "protocol":self .ai_protocol .currentData (),
        "base_url":self .ai_base_url .text ().strip (),
        "model":self .ai_model .text ().strip (),
        "api_key_env":self .ai_key_env .text ().strip (),
        })
        return profile

    def add_ai_profile (self ):
        profile =normalize_profile ({
        "id":f"profile-{len(self.ai_profiles)+1}",
        "name":f"模型 {len(self.ai_profiles)+1}",
        "provider":"custom","protocol":"openai_compatible",
        })
        profile["base_url"] = ""
        self .ai_profiles .append (profile )
        self .refresh_ai_profiles ()
        self .ai_profile_combo .setCurrentIndex (self .ai_profile_combo .count () - 1 )

    def remove_ai_profile (self ):
        profile_id =self .ai_profile_combo .currentData ()
        if not profile_id:
            return
        self .ai_profiles =[p for p in self .ai_profiles if p["id"] != profile_id]
        self .refresh_ai_profiles ()

    def _build_env_tab (self ):
        tab =QWidget ()
        scroll =QScrollArea ()
        scroll .setWidgetResizable (True )
        scroll_w =QWidget ()
        lay =QVBoxLayout (scroll_w )
        lay .setSpacing (12 )
        lay .setContentsMargins (10 ,10 ,10 ,10 )

        lay .addWidget (QLabel ("自定义Python路径(可选):"))
        hpy =QHBoxLayout ()
        self .ed_py =QLineEdit (SETTINGS .get ("python_path",""))
        hpy .addWidget (self .ed_py )
        btn_browse_py =QPushButton ("浏览")
        btn_browse_py .setObjectName ("noHoverBtn")
        btn_browse_py .clicked .connect (self .browse_py )
        hpy .addWidget (btn_browse_py )
        lay .addLayout (hpy )

        lay .addWidget (QLabel ("Java 8路径(可选):"))
        hj8 =QHBoxLayout ()
        self .ed_j8 =QLineEdit (SETTINGS .get ("java8_path","Java_path/Java_8_win/bin"))
        hj8 .addWidget (self .ed_j8 )
        btn_j8 =QPushButton ("浏览")
        btn_j8 .setObjectName ("noHoverBtn")
        btn_j8 .clicked .connect (lambda :self .browse_dir (self .ed_j8 ))
        hj8 .addWidget (btn_j8 )
        lay .addLayout (hj8 )

        lay .addWidget (QLabel ("Java 11路径(可选):"))
        hj11 =QHBoxLayout ()
        self .ed_j11 =QLineEdit (SETTINGS .get ("java11_path","Java_path/Java_11_win/bin"))
        hj11 .addWidget (self .ed_j11 )
        btn_j11 =QPushButton ("浏览")
        btn_j11 .setObjectName ("noHoverBtn")
        btn_j11 .clicked .connect (lambda :self .browse_dir (self .ed_j11 ))
        hj11 .addWidget (btn_j11 )
        lay .addLayout (hj11 )

        lay .addStretch ()
        scroll .setWidget (scroll_w )
        self ._fix_scroll_viewport (scroll ,scroll_w )

        tab_lay =QVBoxLayout (tab )
        tab_lay .setContentsMargins (0 ,0 ,0 ,0 )
        tab_lay .addWidget (scroll )
        self .tab_widget .addTab (tab ,"环境")

    def _build_mcp_tab (self ):
        tab =QWidget ()
        tab .setObjectName ("mcpSettingsTab")
        lay =QVBoxLayout (tab )
        lay .setContentsMargins (16 ,16 ,16 ,16 )
        lay .setSpacing (12 )

        hero =QFrame ()
        hero .setObjectName ("mcpHero")
        hero_lay =QVBoxLayout (hero )
        hero_lay .setContentsMargins (18 ,16 ,18 ,16 )
        hero_lay .setSpacing (7 )
        top =QHBoxLayout ()
        title_box =QVBoxLayout ()
        eyebrow =QLabel ("AGENT BRIDGE / MCP")
        eyebrow .setObjectName ("mcpEyebrow")
        headline =QLabel ("让 Agent 调用 OnlyTools 完成靶场工作")
        headline .setObjectName ("mcpHeadline")
        title_box .addWidget (eyebrow )
        title_box .addWidget (headline )
        top .addLayout (title_box )
        top .addStretch ()
        self .mcp_status_badge =QLabel ()
        self .mcp_status_badge .setObjectName ("mcpStatusBadge")
        top .addWidget (self .mcp_status_badge )
        hero_lay .addLayout (top )
        hint =QLabel (
        "26 个注册命令行/Python 工具可由 Agent 传入参数数组执行；"
        "支持同步、后台任务、结果读取和取消。"
        )
        hint .setObjectName ("mcpHeroHint")
        hint .setWordWrap (True )
        hero_lay .addWidget (hint )
        lay .addWidget (hero )

        control =QFrame ()
        control .setObjectName ("mcpControlCard")
        control_lay =QVBoxLayout (control )
        control_lay .setContentsMargins (16 ,14 ,16 ,14 )
        control_lay .setSpacing (10 )
        switch_row =QHBoxLayout ()
        switch_copy =QVBoxLayout ()
        switch_title =QLabel ("MCP 总开关")
        switch_title .setObjectName ("mcpCardTitle")
        switch_note =QLabel ("关闭后，所有已配置 Agent 的目录调用都会立即被拒绝。")
        switch_note .setObjectName ("mcpSubtle")
        switch_copy .addWidget (switch_title )
        switch_copy .addWidget (switch_note )
        switch_row .addLayout (switch_copy )
        switch_row .addStretch ()
        self .mcp_toggle =QCheckBox ("允许读取")
        self .mcp_toggle .setObjectName ("mcpToggle")
        switch_row .addWidget (self .mcp_toggle )
        control_lay .addLayout (switch_row )

        execution_row =QHBoxLayout ()
        execution_copy =QVBoxLayout ()
        execution_title =QLabel ("受控执行")
        execution_title .setObjectName ("mcpCardTitle")
        execution_note =QLabel ("26 个注册工具可执行；另保留 4 个快捷适配器，支持最长 1 小时后台任务。")
        execution_note .setObjectName ("mcpSubtle")
        execution_copy .addWidget (execution_title )
        execution_copy .addWidget (execution_note )
        execution_row .addLayout (execution_copy )
        execution_row .addStretch ()
        self .mcp_execution_toggle =QCheckBox ("允许执行")
        self .mcp_execution_toggle .setObjectName ("mcpToggle")
        execution_row .addWidget (self .mcp_execution_toggle )
        control_lay .addLayout (execution_row )

        metrics =QHBoxLayout ()
        metrics .setSpacing (8 )
        self .mcp_runtime_value =self ._mcp_metric (metrics ,"运行时")
        self .mcp_policy_value =self ._mcp_metric (metrics ,"白名单策略")
        self .mcp_tools_value =self ._mcp_metric (metrics ,"开放工具")
        self .mcp_transport_value =self ._mcp_metric (metrics ,"启动方式")
        control_lay .addLayout (metrics )
        lay .addWidget (control )

        config_card =QFrame ()
        config_card .setObjectName ("mcpControlCard")
        config_lay =QVBoxLayout (config_card )
        config_lay .setContentsMargins (16 ,14 ,16 ,14 )
        config_lay .setSpacing (8 )
        config_head =QHBoxLayout ()
        config_head .addWidget (QLabel ("客户端接入配置"))
        config_head .addStretch ()
        self .mcp_config_kind =QComboBox ()
        self .mcp_config_kind .addItem ("Codex · config.toml","codex")
        self .mcp_config_kind .addItem ("通用客户端 · JSON","json")
        self .mcp_config_kind .currentIndexChanged .connect (self ._refresh_mcp_config )
        config_head .addWidget (self .mcp_config_kind )
        config_lay .addLayout (config_head )
        self .mcp_config_preview =QPlainTextEdit ()
        self .mcp_config_preview .setObjectName ("mcpConfigPreview")
        self .mcp_config_preview .setReadOnly (True )
        self .mcp_config_preview .setMaximumHeight (118 )
        config_lay .addWidget (self .mcp_config_preview )
        action_row =QHBoxLayout ()
        self .mcp_test_button =QPushButton ("测试连接")
        self .mcp_test_button .setObjectName ("mcpSecondaryButton")
        self .mcp_test_button .clicked .connect (self ._test_mcp_connection )
        self .mcp_copy_button =QPushButton ("复制配置")
        self .mcp_copy_button .setObjectName ("mcpPrimaryButton")
        self .mcp_copy_button .clicked .connect (self ._copy_mcp_config )
        action_row .addWidget (self .mcp_test_button )
        action_row .addWidget (self .mcp_copy_button )
        action_row .addStretch ()
        self .mcp_test_result =QLabel ("尚未测试")
        self .mcp_test_result .setObjectName ("mcpSubtle")
        action_row .addWidget (self .mcp_test_result )
        config_lay .addLayout (action_row )
        lay .addWidget (config_card )
        lay .addStretch ()

        surface =THEME .get ("surface","#171A1F")
        content_bg =THEME .get ("content_bg","#111318")
        border =THEME .get ("border","#343942")
        primary =THEME .get ("primary","#F59E0B")
        text =THEME .get ("text","#F5F1E8")
        secondary =THEME .get ("text_secondary","#A7ABB3")
        tab .setStyleSheet (f"""
        QFrame#mcpHero {{ background: {content_bg}; border: 1px solid {primary}; border-radius: 14px; }}
        QLabel#mcpEyebrow {{ color: {primary}; font-size: 10px; font-weight: 700; letter-spacing: 1px; }}
        QLabel#mcpHeadline {{ color: {text}; font-size: 19px; font-weight: 700; }}
        QLabel#mcpHeroHint, QLabel#mcpSubtle {{ color: {secondary}; font-size: 11px; }}
        QLabel#mcpStatusBadge {{ color: {primary}; background: {surface}; border: 1px solid {border}; border-radius: 10px; padding: 6px 11px; font-weight: 700; }}
        QFrame#mcpControlCard {{ background: {surface}; border: 1px solid {border}; border-radius: 12px; }}
        QLabel#mcpCardTitle {{ color: {text}; font-size: 14px; font-weight: 700; }}
        QFrame#mcpMetric {{ background: {content_bg}; border: 1px solid {border}; border-radius: 9px; }}
        QLabel#mcpMetricCaption {{ color: {secondary}; font-size: 10px; }}
        QLabel#mcpMetricValue {{ color: {text}; font-size: 12px; font-weight: 700; }}
        QCheckBox#mcpToggle {{ color: {text}; spacing: 8px; font-weight: 700; }}
        QPlainTextEdit#mcpConfigPreview {{ background: {content_bg}; color: {text}; border: 1px solid {border}; border-radius: 9px; padding: 8px; font-family: Consolas; font-size: 11px; }}
        QPushButton#mcpPrimaryButton {{ background: {primary}; color: #17120A; border: none; border-radius: 9px; padding: 8px 15px; font-weight: 700; }}
        QPushButton#mcpSecondaryButton {{ background: transparent; color: {text}; border: 1px solid {border}; border-radius: 9px; padding: 8px 15px; font-weight: 600; }}
        """)

        self .mcp_toggle .toggled .connect (self ._on_mcp_toggle )
        self .mcp_execution_toggle .toggled .connect (self ._on_mcp_execution_toggle )
        self ._refresh_mcp_panel ()
        self ._refresh_mcp_config ()
        self .tab_widget .addTab (tab ,"MCP")

    def _mcp_metric (self ,layout ,caption ):
        frame =QFrame ()
        frame .setObjectName ("mcpMetric")
        box =QVBoxLayout (frame )
        box .setContentsMargins (10 ,8 ,10 ,8 )
        box .setSpacing (2 )
        label =QLabel (caption )
        label .setObjectName ("mcpMetricCaption")
        value =QLabel ("—")
        value .setObjectName ("mcpMetricValue")
        box .addWidget (label )
        box .addWidget (value )
        layout .addWidget (frame ,1 )
        return value

    def _refresh_mcp_panel (self ):
        try :
            status =self .mcp_manager .status ()
        except McpStateError as exc :
            self .mcp_status_badge .setText ("状态文件异常")
            self .mcp_test_result .setText (str (exc ))
            self .mcp_toggle .setEnabled (False )
            return
        self .mcp_toggle .blockSignals (True )
        self .mcp_toggle .setChecked (status ["enabled"])
        self .mcp_toggle .blockSignals (False )
        self .mcp_execution_toggle .blockSignals (True )
        self .mcp_execution_toggle .setChecked (status ["execution_enabled"])
        self .mcp_execution_toggle .blockSignals (False )
        self .mcp_execution_toggle .setEnabled (
        status ["enabled"]and status ["execution_policy_ready"]
        )
        self .mcp_status_badge .setText (
        f"已启用 · {status['approved_total']} 项白名单" if status ["enabled"] else "已关闭 · 拒绝目录访问"
        )
        self .mcp_runtime_value .setText ("就绪" if status ["runtime_ready"]else "缺失")
        self .mcp_policy_value .setText ("只读" if status ["policy_ready"]else "异常")
        self .mcp_tools_value .setText (str (status ["approved_total"]))
        self .mcp_transport_value .setText ("按需 stdio")
        self .mcp_test_button .setEnabled (status ["enabled"])

    def _on_mcp_toggle (self ,enabled ):
        try :
            self .mcp_manager .set_enabled (enabled )
        except McpStateError as exc :
            self .mcp_toggle .blockSignals (True )
            self .mcp_toggle .setChecked (not enabled )
            self .mcp_toggle .blockSignals (False )
            QMessageBox .warning (self ,"MCP 状态保存失败",str (exc ))
            return
        self .mcp_test_result .setText (
        "已启用；现有 Agent 下一次调用立即生效" if enabled else "已关闭；Agent 目录调用已被拒绝"
        )
        self ._refresh_mcp_panel ()

    def _on_mcp_execution_toggle (self ,enabled ):
        try :
            self .mcp_manager .set_execution_enabled (enabled )
        except McpStateError as exc :
            self .mcp_execution_toggle .blockSignals (True )
            self .mcp_execution_toggle .setChecked (not enabled )
            self .mcp_execution_toggle .blockSignals (False )
            QMessageBox .warning (self ,"MCP 执行状态保存失败",str (exc ))
            return
        self .mcp_test_result .setText (
        f"靶场执行已启用 · {self.mcp_manager.status()['registered_runnable_total']} 个注册工具"
        if enabled else "受控执行已关闭；资料查询仍可使用"
        )
        self ._refresh_mcp_panel ()

    def _refresh_mcp_config (self ):
        if not hasattr (self ,"mcp_config_preview"):
            return
        try :
            kind =str (self .mcp_config_kind .currentData ()or "codex")
            self .mcp_config_preview .setPlainText (self .mcp_manager .client_config (kind ))
        except McpStateError as exc :
            self .mcp_config_preview .setPlainText (str (exc ))

    def _copy_mcp_config (self ):
        QApplication .clipboard ().setText (self .mcp_config_preview .toPlainText ())
        self .mcp_copy_button .setText ("已复制")
        QTimer .singleShot (1400 ,lambda :self .mcp_copy_button .setText ("复制配置"))

    def _test_mcp_connection (self ):
        if self .mcp_test_thread is not None :
            return
        self .mcp_test_button .setEnabled (False )
        self .mcp_test_button .setText ("握手中…")
        self .mcp_test_result .setText ("正在启动隔离测试进程")
        thread =QThread (self )
        worker =McpConnectionWorker (self .mcp_manager )
        worker .moveToThread (thread )
        thread .started .connect (worker .run )
        worker .finished .connect (self ._on_mcp_test_finished )
        worker .finished .connect (thread .quit )
        worker .finished .connect (worker .deleteLater )
        thread .finished .connect (thread .deleteLater )
        thread .finished .connect (self ._clear_mcp_test_thread )
        self .mcp_test_thread =thread
        self .mcp_test_worker =worker
        thread .start ()

    def _on_mcp_test_finished (self ,result ):
        ok =bool (result .get ("ok"))
        self .mcp_test_result .setText (
        "连接正常 · 14 个能力（26 个注册工具可执行）" if ok else "测试失败 · " + str (result .get ("message","未知错误"))
        )
        self .mcp_test_result .setStyleSheet (
        "color: #34D399; font-size: 11px;" if ok else "color: #EF4444; font-size: 11px;"
        )
        self .mcp_test_button .setText ("再次测试")
        self .mcp_test_button .setEnabled (self .mcp_manager .is_enabled ())

    def _clear_mcp_test_thread (self ):
        self .mcp_test_thread =None
        self .mcp_test_worker =None

    def _build_advanced_tab (self ):
        tab =QWidget ()
        scroll =QScrollArea ()
        scroll .setWidgetResizable (True )
        scroll_w =QWidget ()
        lay =QVBoxLayout (scroll_w )
        lay .setSpacing (12 )
        lay .setContentsMargins (10 ,10 ,10 ,10 )

        lay .addWidget (QLabel ("命令行默认调用(程序内部打开CMD/PowerShell后生效):"))

        self .cli_python_list =list (SETTINGS .get ("cli_python_interpreters",[])or [])
        self .cli_java_list =list (SETTINGS .get ("cli_java_interpreters",[])or [])

        lay .addWidget (QLabel ("Python解释器:"))
        cli_py_row =QHBoxLayout ()
        self .cb_cli_py =QComboBox ()
        cli_py_row .addWidget (self .cb_cli_py )
        btn_add_cli_py =QPushButton ("新增")
        btn_add_cli_py .setObjectName ("noHoverBtn")
        btn_add_cli_py .clicked .connect (self .add_cli_python )
        cli_py_row .addWidget (btn_add_cli_py )
        btn_del_cli_py =QPushButton ("删除")
        btn_del_cli_py .setObjectName ("noHoverBtn")
        btn_del_cli_py .clicked .connect (self .del_cli_python )
        cli_py_row .addWidget (btn_del_cli_py )
        lay .addLayout (cli_py_row )

        lay .addWidget (QLabel ("Java解释器:"))
        cli_java_row =QHBoxLayout ()
        self .cb_cli_java =QComboBox ()
        cli_java_row .addWidget (self .cb_cli_java )
        btn_add_cli_java =QPushButton ("新增")
        btn_add_cli_java .setObjectName ("noHoverBtn")
        btn_add_cli_java .clicked .connect (self .add_cli_java )
        cli_java_row .addWidget (btn_add_cli_java )
        btn_del_cli_java =QPushButton ("删除")
        btn_del_cli_java .setObjectName ("noHoverBtn")
        btn_del_cli_java .clicked .connect (self .del_cli_java )
        cli_java_row .addWidget (btn_del_cli_java )
        lay .addLayout (cli_java_row )

        self .refresh_cli_defaults ()

        lay .addWidget (QLabel (""))
        lay .addWidget (QLabel ("快捷键设置:"))

        ss_row =QHBoxLayout ()
        ss_row .addWidget (QLabel ("截图快捷键:"))
        self .ed_screenshot_key =QLineEdit ()
        self .ed_screenshot_key .setPlaceholderText ("点击后按下组合键")
        existing_ss =SETTINGS .get ("screenshot_hotkey","")
        if existing_ss :
            self .ed_screenshot_key .setText (existing_ss )
        self .ed_screenshot_key .keyPressEvent =self ._capture_screenshot_key
        ss_row .addWidget (self .ed_screenshot_key )
        btn_clear_ss =QPushButton ("清除")
        btn_clear_ss .setObjectName ("noHoverBtn")
        btn_clear_ss .clicked .connect (self .ed_screenshot_key .clear )
        ss_row .addWidget (btn_clear_ss )
        lay .addLayout (ss_row )

        qo_row =QHBoxLayout ()
        qo_row .addWidget (QLabel ("快捷启动面板:"))
        self .ed_quick_open_key =QLineEdit ()
        self .ed_quick_open_key .setPlaceholderText ("点击后按下组合键")
        existing_qo =SETTINGS .get ("quick_open_hotkey","")
        if existing_qo :
            self .ed_quick_open_key .setText (existing_qo )
        self .ed_quick_open_key .keyPressEvent =self ._capture_quick_open_key
        qo_row .addWidget (self .ed_quick_open_key )
        btn_clear_qo =QPushButton ("清除")
        btn_clear_qo .setObjectName ("noHoverBtn")
        btn_clear_qo .clicked .connect (self .ed_quick_open_key .clear )
        qo_row .addWidget (btn_clear_qo )
        lay .addLayout (qo_row )

        lay .addWidget (QLabel (""))
        lay .addWidget (QLabel ("终端设置:"))

        term_save_row =QHBoxLayout ()
        term_save_row .addWidget (QLabel ("关闭标签时:"))
        self .cb_term_save =QComboBox ()
        self .cb_term_save .addItems (["有内容时询问","总是询问","总是自动保存","总是丢弃"])
        term_save_map ={"prompt_if_content":0,"prompt":1,"always_save":2,"always_discard":3}
        ts_idx =term_save_map .get (SETTINGS .get ("terminal_save_prompt","prompt_if_content"),0)
        self .cb_term_save .setCurrentIndex (ts_idx )
        term_save_row .addWidget (self .cb_term_save )
        lay .addLayout (term_save_row )

        term_shell_row =QHBoxLayout ()
        term_shell_row .addWidget (QLabel ("默认Shell:"))
        self .cb_term_shell =QComboBox ()
        self .cb_term_shell .addItems (["CMD","PowerShell"])
        shell_idx =0 if SETTINGS .get ("terminal_default_shell","cmd")=="cmd" else 1
        self .cb_term_shell .setCurrentIndex (shell_idx )
        term_shell_row .addWidget (self .cb_term_shell )
        lay .addLayout (term_shell_row )

        lay .addStretch ()
        scroll .setWidget (scroll_w )
        self ._fix_scroll_viewport (scroll ,scroll_w )

        tab_lay =QVBoxLayout (tab )
        tab_lay .setContentsMargins (0 ,0 ,0 ,0 )
        tab_lay .addWidget (scroll )
        self .tab_widget .addTab (tab ,"高级")

    def browse_py (self ):
        fi ,_ =QFileDialog .getOpenFileName (self ,"选择Python可执行文件")
        if fi :
            self .ed_py .setText (fi )

    def browse_dir (self ,line_edit ):
        d =QFileDialog .getExistingDirectory (self ,"选择目录")
        if d :
            line_edit .setText (d )

    def _fix_scroll_viewport (self ,scroll ,content_widget =None ):
        surface =THEME .get ("surface","#000000")
        bg =QColor (surface )
        is_transparent =not bg .isValid ()or bg .alpha ()<200

        if is_transparent :
            viewport =scroll .viewport ()
            if viewport :
                viewport .setAutoFillBackground (False )
                viewport .setStyleSheet ("QWidget { background: transparent; }")
            if content_widget is not None :
                content_widget .setAutoFillBackground (False )
                content_widget .setStyleSheet ("QWidget { background: transparent; }")
            return

        hex_color =bg .name ()
        viewport =scroll .viewport ()
        if viewport :
            viewport .setObjectName ("_themeVP" )
            viewport .setStyleSheet (
            f"QWidget#_themeVP {{ background-color: {hex_color }; }}"
            )
            viewport .setAutoFillBackground (True )
            pal =viewport .palette ()
            pal .setColor (QPalette .ColorRole .Window ,bg )
            viewport .setPalette (pal )

        if content_widget is not None :
            content_widget .setObjectName ("_scrollContent" )
            content_widget .setStyleSheet (
            f"QWidget#_scrollContent {{ background-color: {hex_color }; }}"
            )
            content_widget .setAutoFillBackground (True )
            pal2 =content_widget .palette ()
            pal2 .setColor (QPalette .ColorRole .Window ,bg )
            content_widget .setPalette (pal2 )

    def browse_bg_image (self ):
        fi ,_ =QFileDialog .getOpenFileName (
        self ,"选择图片","","图片文件 (*.png *.jpg *.jpeg *.bmp *.gif)"
        )
        if fi :
            ext =os .path .splitext (fi )[1 ].lower ()
            if ext not in (".png",".jpg",".jpeg",".bmp",".gif"):
                QMessageBox .warning (self ,"错误","仅支持png, jpg, jpeg, bmp, gif图片格式！")
                return 
            self .ed_bg_path .setText (fi )

    def on_theme_changed (self ,txt ):
        if txt =="自定义背景":
            self .bg_path_widget .show ()
        else :
            self .bg_path_widget .hide ()
            self .ed_bg_path .setText ("")

    def _capture_hotkey_common (self ,event ,line_edit ):
        mods =[]
        if event .modifiers ()&Qt .KeyboardModifier .ControlModifier :
            mods .append ("Ctrl")
        if event .modifiers ()&Qt .KeyboardModifier .AltModifier :
            mods .append ("Alt")
        if event .modifiers ()&Qt .KeyboardModifier .ShiftModifier :
            mods .append ("Shift")
        if event .key ()in (Qt .Key .Key_Control ,Qt .Key .Key_Alt ,Qt .Key .Key_Shift ):
            return
        keystr =QKeySequence (event .key ()).toString ()
        if not keystr :
            return
        final ="+".join (mods +[keystr ])
        line_edit .setText (final )

    def _capture_screenshot_key (self ,event ):
        self ._capture_hotkey_common (event ,self .ed_screenshot_key )

    def _capture_quick_open_key (self ,event ):
        self ._capture_hotkey_common (event ,self .ed_quick_open_key )

    def reset_settings (self ):
        from config import DEFAULT_SETTINGS 

        msg =QMessageBox (self )
        msg .setWindowTitle ("确认重置")
        msg .setText ("确定要将所有设置重置为默认值吗？不会删除已添加的工具和分类。")
        msg .setStandardButtons (QMessageBox .StandardButton .Yes |QMessageBox .StandardButton .No )
        r =msg .exec ()
        if r ==QMessageBox .StandardButton .Yes :
            self .chk_confirm .setChecked (DEFAULT_SETTINGS ["confirm_exit"])
            if DEFAULT_SETTINGS ["exit_mode"]=="tray":
                self .cb_exit .setCurrentText ("最小化到托盘")
            elif DEFAULT_SETTINGS ["exit_mode"]=="quit":
                self .cb_exit .setCurrentText ("直接退出")
            else :
                self .cb_exit .setCurrentText ("每次询问")

            theme_map ={
            "onlytools":"OnlyTools",
            "dark":"深色",
            "light":"浅色",
            "eye_care":"护眼",
            "pink":"粉色",
            "blue":"蓝色",
            "cyberpunk":"cyberpunk",
            "red_blue_glass":"红蓝渐变",
            "Titanium_silver":"钛银金属",
            "sandstone_gray":"砂岩暖灰",
            "liquid_glass":"清爽",
            "custom_image":"自定义背景"
            }
            df_theme =theme_map .get (DEFAULT_SETTINGS ["theme"],"深色")
            self .cb_theme .setCurrentText (df_theme )

            if DEFAULT_SETTINGS ["display_mode"]=="paged":
                self .cb_display_mode .setCurrentText ("paged(分页)")
            else :
                self .cb_display_mode .setCurrentText ("scroll(滚动)")

            self .ed_py .setText (DEFAULT_SETTINGS ["python_path"])
            self .ed_j8 .setText (DEFAULT_SETTINGS ["java8_path"])
            self .ed_j11 .setText (DEFAULT_SETTINGS ["java11_path"])
            self .ed_bg_path .setText ("")

            self .cli_python_list =list (DEFAULT_SETTINGS .get ("cli_python_interpreters",[])or [])
            self .cli_java_list =list (DEFAULT_SETTINGS .get ("cli_java_interpreters",[])or [])
            self .refresh_cli_defaults ()
            try :
                self .cb_cli_py .setCurrentIndex (0 )
            except Exception :
                pass 
            try :
                self .cb_cli_java .setCurrentIndex (0 )
            except Exception :
                pass 

    def refresh_cli_defaults (self ):
        self .cb_cli_py .clear ()
        self .cb_cli_py .addItem ("(不指定)","")
        for item in self .cli_python_list :
            nm =str (item .get ("name","")).strip ()
            p =str (item .get ("path","")).strip ()
            if nm and p :
                self .cb_cli_py .addItem (f"{nm}  [{p}]",nm )

        self .cb_cli_java .clear ()
        self .cb_cli_java .addItem ("(不指定)","")
        for item in self .cli_java_list :
            nm =str (item .get ("name","")).strip ()
            p =str (item .get ("path","")).strip ()
            if nm and p :
                self .cb_cli_java .addItem (f"{nm}  [{p}]",nm )

        want_py =str (SETTINGS .get ("cli_default_python","")).strip ()
        if want_py :
            idx =self .cb_cli_py .findData (want_py )
            if idx >=0 :
                self .cb_cli_py .setCurrentIndex (idx )

        want_java =str (SETTINGS .get ("cli_default_java","")).strip ()
        if want_java :
            idx =self .cb_cli_java .findData (want_java )
            if idx >=0 :
                self .cb_cli_java .setCurrentIndex (idx )

    def add_cli_python (self ):
        name ,ok =QInputDialog .getText (self ,"名称","Python解释器名称：")
        if not ok or not name .strip ():
            return 
        name =name .strip ()
        norm =name .casefold ()
        for it in (self .cli_python_list or []):
            if str (it .get ("name","")).strip ().casefold ()==norm :
                QMessageBox .warning (self ,"错误","已存在同名解释器名称")
                return 
        for it in (self .cli_java_list or []):
            if str (it .get ("name","")).strip ().casefold ()==norm :
                QMessageBox .warning (self ,"错误","已存在同名解释器名称")
                return 

        path ,ok2 =QFileDialog .getOpenFileName (self ,"选择Python可执行文件")
        if not ok2 or not path :
            return 
        if not os .path .isfile (path ):
            QMessageBox .warning (self ,"错误","请选择 python.exe 可执行文件")
            return 

        self .cli_python_list .append ({"name":name ,"path":path })
        self .refresh_cli_defaults ()

    def del_cli_python (self ):
        nm =self .cb_cli_py .currentData ()
        if not nm :
            QMessageBox .warning (self ,"错误","没有选中要删除的Python解释器")
            return 
        self .cli_python_list =[x for x in self .cli_python_list if str (x .get ("name",""))!=str (nm )]
        self .refresh_cli_defaults ()

    def add_cli_java (self ):
        name ,ok =QInputDialog .getText (self ,"名称","Java解释器名称：")
        if not ok or not name .strip ():
            return 
        name =name .strip ()
        norm =name .casefold ()
        for it in (self .cli_java_list or []):
            if str (it .get ("name","")).strip ().casefold ()==norm :
                QMessageBox .warning (self ,"错误","已存在同名解释器名称")
                return 
        for it in (self .cli_python_list or []):
            if str (it .get ("name","")).strip ().casefold ()==norm :
                QMessageBox .warning (self ,"错误","已存在同名解释器名称")
                return 

        path =QFileDialog .getExistingDirectory (self ,"选择Java目录")
        if not path :
            return 
        if not os .path .isdir (path ):
            QMessageBox .warning (self ,"错误","Java路径请选择目录")
            return 

        self .cli_java_list .append ({"name":name ,"path":path })
        self .refresh_cli_defaults ()

    def del_cli_java (self ):
        nm =self .cb_cli_java .currentData ()
        if not nm :
            QMessageBox .warning (self ,"错误","没有选中要删除的Java解释器")
            return 
        self .cli_java_list =[x for x in self .cli_java_list if str (x .get ("name",""))!=str (nm )]
        self .refresh_cli_defaults ()

    def _on_health_check (self ):
        try :
            from services .tool_health import ToolHealthChecker
            from config import load_tools
            tools =load_tools ()
            checker =ToolHealthChecker ()
            status =checker .check_all (tools )
            missing =sum (1 for v in status .values ()if v =="missing")
            ok =sum (1 for v in status .values ()if v =="ok")
            self ._health_result_label .setText (f"共 {len(status)} 个工具: {ok} 正常, {missing} 缺失")
            self ._health_result_label .setStyleSheet (
                "color: #4CAF50; font-size: 11px;" if missing ==0 else "color: #FF8C00; font-size: 11px;"
            )
            if missing >0 :
                missing_names =[k for k ,v in status .items ()if v =="missing"]
                QMessageBox .information (
                self ,"健康检查结果",
                f"共 {len(status)} 个工具\n正常: {ok}\n缺失: {missing}\n\n缺失工具:\n" +
                "\n".join (missing_names [:20 ])
                )
            else :
                QMessageBox .information (self ,"健康检查结果",f"共 {len(status)} 个工具，全部正常！")
        except Exception as e :
            self ._health_result_label .setText (f"检查失败: {e}")
            self ._health_result_label .setStyleSheet ("color: #EF4444; font-size: 11px;")

    def save_settings (self ):
        from config import SETTINGS ,save_settings

        exit_map ={
        "每次询问":"ask",
        "最小化到托盘":"tray",
        "直接退出":"quit"
        }
        ex =exit_map .get (self .cb_exit .currentText (),"ask")

        theme_map ={
        "OnlyTools":"onlytools",
        "深色":"dark",
        "浅色":"light",
        "护眼":"eye_care",
        "粉色":"pink",
        "蓝色":"blue",
        "cyberpunk":"cyberpunk",
        "红蓝渐变":"red_blue_glass",
        "钛银金属":"Titanium_silver",
        "砂岩暖灰":"sandstone_gray",
        "清爽":"liquid_glass",
        "自定义背景":"custom_image"
        }
        themetxt =self .cb_theme .currentText ()
        theme_key =theme_map .get (themetxt ,"dark")

        dsp ="scroll"
        if self .cb_display_mode .currentText ()=="paged(分页)":
            dsp ="paged"

        new_s =dict (SETTINGS )
        new_s ["confirm_exit"]=self .chk_confirm .isChecked ()
        new_s ["exit_mode"]=ex 
        new_s ["python_path"]=self .ed_py .text ().strip ()
        new_s ["java8_path"]=self .ed_j8 .text ().strip ()
        new_s ["java11_path"]=self .ed_j11 .text ().strip ()
        new_s ["display_mode"]=dsp 

        new_s ["cli_python_interpreters"]=list (self .cli_python_list )
        new_s ["cli_java_interpreters"]=list (self .cli_java_list )
        new_s ["cli_default_python"]=str (self .cb_cli_py .currentData ()or "").strip ()
        new_s ["cli_default_java"]=str (self .cb_cli_java .currentData ()or "").strip ()

        self ._capture_ai_profile ()
        for index, profile in enumerate (self .ai_profiles ):
            normalized =normalize_profile (profile,index )
            errors =validate_profile (normalized )
            if errors :
                QMessageBox .warning (self ,"AI 模型配置不完整",f"{normalized['name']}：\n" + "\n".join (errors ))
                return
            self .ai_profiles [index ]=normalized
        new_s ["ai_profiles"]=list (self .ai_profiles )
        new_s ["ai_active_profile"]=str (self .ai_profile_combo .currentData ()or "").strip ()

        if new_s ["cli_default_python"]:
            if not any (str (x .get ("name",""))==new_s ["cli_default_python"]for x in new_s ["cli_python_interpreters"]):
                new_s ["cli_default_python"]=""
        if new_s ["cli_default_java"]:
            if not any (str (x .get ("name",""))==new_s ["cli_default_java"]for x in new_s ["cli_java_interpreters"]):
                new_s ["cli_default_java"]=""

        if theme_key =="custom_image":
            bg_path =self .ed_bg_path .text ().strip ()
            ext =os .path .splitext (bg_path )[1 ].lower ()
            if not bg_path or not os .path .isfile (bg_path ):
                QMessageBox .warning (self ,"错误","必须选择一张图片作为自定义背景！")
                return 
            if ext not in (".png",".jpg",".jpeg",".bmp",".gif"):
                QMessageBox .warning (self ,"错误","仅支持png, jpg, jpeg, bmp, gif图片格式！")
                return 
            new_s ["custom_bg_path"]=bg_path 
        else :
            new_s ["custom_bg_path"]=""
        new_s ["theme"]=theme_key

        new_s ["screenshot_hotkey"]=self .ed_screenshot_key .text ().strip ()
        new_s ["quick_open_hotkey"]=self .ed_quick_open_key .text ().strip ()

        term_save_map ={"有内容时询问":"prompt_if_content","总是询问":"prompt","总是自动保存":"always_save","总是丢弃":"always_discard"}
        new_s ["terminal_save_prompt"]=term_save_map .get (self .cb_term_save .currentText (),"prompt_if_content")
        new_s ["terminal_default_shell"]="cmd" if self .cb_term_shell .currentText ()=="CMD" else "powershell"
        new_s ["terminal_font_size"]=10

        if save_settings (new_s ):
            self .settings_changed .emit (new_s )

        self .accept ()
