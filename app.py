"""
Trends Dashboard - メインアプリケーション
機能別に分割されたモジュールを使用
"""

import os
from dotenv import load_dotenv
from flask import Flask, render_template

# .env をアプリルートから明示的に読み込み（cwd に依存しない）
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
load_dotenv(dotenv_path=_env_path)
load_dotenv()  # cwd の .env も併用
from config.app_config import AppConfig
from database_config import TrendsCache
from managers.trend_managers import initialize_managers
from routes.trend_routes import trend_bp
from routes.data_routes import data_bp
from services.subscription.subscription_routes import subscription_bp
from routes.waitlist_routes import waitlist_bp
from routes.billing_routes import billing_bp
from services.scheduler.scheduler_manager import TrendsScheduler
from utils.logger_config import get_logger

# ロガーの初期化
logger = get_logger(__name__)

# Fly ヘルスチェックはカスタムドメインへ飛ばさない
_FLY_DEV_REDIRECT_SKIP_PATHS = frozenset({
    "/health",
    "/healthz",
    # POST の 301 はボディが落ちる。Ping / Webhook は fly.dev でも受ける。
    "/api/billing/gumroad/ping",
    "/api/billing/payjp/webhook",
})


def _is_fly_dev_host(host: str) -> bool:
    """Host ヘッダが *.fly.dev かどうか（ポート除去後）。"""
    hostname = (host or "").split(":", 1)[0].strip().lower()
    return hostname.endswith(".fly.dev")


def create_app():
    """Flaskアプリケーションを作成（エラーが発生しても必ずアプリを返す）"""
    logger.info("🚀 アプリケーション初期化開始")
    
    try:
        app = Flask(__name__)
        logger.info("✅ Flaskアプリケーション作成完了")
    except Exception as e:
        logger.error(f"❌ Flaskアプリケーション作成エラー: {e}", exc_info=True)
        raise  # Flaskアプリ作成に失敗した場合は再スロー
    
    # 設定を適用
    try:
        config = AppConfig.get_config_dict()
        app.config.update(config)
        logger.info("✅ アプリケーション設定適用完了")
        # USE_DUMMY_DATA を os.environ に同期（全マネージャーの _is_dummy_mode() で確実に参照されるようにする）
        if app.config.get('USE_DUMMY_DATA'):
            os.environ['USE_DUMMY_DATA'] = 'true'
            logger.info("🎭 USE_DUMMY_DATA が有効です。トレンドAPIはダミーデータを返します（ローカル用）。")
        else:
            os.environ['USE_DUMMY_DATA'] = 'false'
    except Exception as e:
        logger.error(f"❌ 設定適用エラー: {e}", exc_info=True)
        # 設定が失敗してもデフォルト設定で続行
        app.config.update({
            'DEBUG': False,
            'HOST': '0.0.0.0',
            'PORT': 8080
        })
        logger.warning("⚠️ デフォルト設定で続行します")
    
    # Blueprintを登録（エラーが発生しても続行）
    try:
        app.register_blueprint(trend_bp)
        logger.info("✅ trend_bp Blueprint登録完了")
    except Exception as e:
        logger.error(f"❌ trend_bp登録エラー: {e}", exc_info=True)
    
    try:
        app.register_blueprint(data_bp)
        logger.info("✅ data_bp Blueprint登録完了")
    except Exception as e:
        logger.error(f"❌ data_bp登録エラー: {e}", exc_info=True)
    
    try:
        app.register_blueprint(subscription_bp)
        logger.info("✅ subscription_bp Blueprint登録完了")
    except Exception as e:
        logger.error(f"❌ subscription_bp登録エラー: {e}", exc_info=True)
    
    try:
        app.register_blueprint(waitlist_bp)
        logger.info("✅ waitlist_bp Blueprint登録完了")
    except Exception as e:
        logger.error(f"❌ waitlist_bp登録エラー: {e}", exc_info=True)

    try:
        app.register_blueprint(billing_bp)
        logger.info("✅ billing_bp Blueprint登録完了")
    except Exception as e:
        logger.error(f"❌ billing_bp登録エラー: {e}", exc_info=True)
    
    # データベースを初期化（接続失敗時は警告のみでアプリは起動を続行）
    cache = None
    try:
        cache = TrendsCache()
        if not cache.pool:
            # 接続プールを再試行
            try:
                cache.connect()
            except Exception as connect_error:
                logger.error(f"❌ データベース接続エラー: {connect_error}")
                logger.warning("⚠️ データベース接続に失敗しましたが、アプリは起動を続行します（一部機能が制限される可能性があります）")
                cache = None
        
        # データベース接続が成功した場合のみテーブルを作成
        if cache and cache.pool:
            try:
                if not cache.init_database():
                    logger.warning("⚠️ データベーステーブル作成に失敗しましたが、アプリは起動を続行します")
                else:
                    logger.info("✅ データベース初期化完了")
            except Exception as init_error:
                logger.error(f"❌ データベーステーブル作成エラー: {init_error}")
                logger.warning("⚠️ データベーステーブル作成に失敗しましたが、アプリは起動を続行します")
            # init_database が途中で失敗してもスケジューラが動くよう、scheduler_lock を起動時に保証
            try:
                if hasattr(cache, 'ensure_scheduler_lock_ready'):
                    cache.ensure_scheduler_lock_ready()
            except Exception as lock_err:
                logger.warning("⚠️ scheduler_lock 起動時準備をスキップ: %s", lock_err)
        else:
            logger.warning("⚠️ データベース接続が確立されていません。一部機能が制限される可能性があります")
    except Exception as e:
        logger.error(f"❌ データベース初期化エラー: {e}", exc_info=True)
        logger.warning("⚠️ データベース初期化に失敗しましたが、アプリは起動を続行します（一部機能が制限される可能性があります）")
        cache = None
    
    # cacheをapp.configに保存（healthエンドポイントで使用）
    app.config['TRENDS_CACHE'] = cache
    
    # BigQueryクライアントを初期化（TrendsCacheクラスに統合済み）
    try:
        logger.info("✅ BigQueryクライアント初期化完了（TrendsCacheクラスに統合済み）")
    except Exception as e:
        logger.warning(f"⚠️ BigQueryクライアント初期化警告: {e}")
    
    # マネージャーを初期化（エラーが発生しても続行）
    try:
        app.config['TREND_MANAGERS'] = initialize_managers()
        manager_count = len([m for m in app.config['TREND_MANAGERS'].values() if m is not None])
        logger.info(f"✅ トレンドマネージャー初期化完了（{manager_count}個のマネージャーが初期化されました）")
    except Exception as e:
        logger.error(f"❌ トレンドマネージャー初期化エラー: {e}", exc_info=True)
        app.config['TREND_MANAGERS'] = {}
        logger.warning("⚠️ トレンドマネージャーを空の辞書で初期化しました（一部機能が制限されます）")
    
    # スケジューラーを初期化（環境変数で制御可能、エラーが発生しても続行）
    scheduler = None
    try:
        if config.get('ENABLE_SCHEDULER', True):
            try:
                scheduler = TrendsScheduler(app)
                app.config['SCHEDULER'] = scheduler
                logger.info("✅ スケジューラーを初期化しました")
            except Exception as e:
                logger.error(f"❌ スケジューラー初期化エラー: {e}", exc_info=True)
                scheduler = None
                app.config['SCHEDULER'] = None
                logger.warning("⚠️ スケジューラーは無効です（一部機能が制限されます）")
        else:
            scheduler = None
            app.config['SCHEDULER'] = None
            logger.info("🔄 スケジューラーは無効化されています（ENABLE_SCHEDULER=false）")
    except Exception as e:
        logger.error(f"❌ スケジューラー設定エラー: {e}", exc_info=True)
        scheduler = None
        app.config['SCHEDULER'] = None
    
    # テンプレートにグローバル変数を提供
    @app.context_processor
    def inject_config():
        """テンプレートで使用できる設定を注入"""
        show_local_ai_summary_mock = (
            AppConfig.DEBUG
            and (os.getenv('FLY_APP_NAME') or '').strip() == ''
            and os.getenv('ENABLE_LOCAL_AI_SUMMARY_MOCK', 'true').lower() in ('1', 'true', 'yes')
        )
        ai_summary_mock = {
            'today_label': '対象日: 2026-05-03 (07/13/19/01)',
            'week_label': '対象週: 2026-04-27 - 2026-05-03',
            'today_top5': [
                '生成AIエージェント運用（JP/US両方で継続）',
                '地政学リスクとサプライチェーン再編',
                '半導体投資関連トピックの再上昇',
                'サイバーセキュリティ脆弱性対応',
                '公共調達・行政DX関連キーワード',
            ],
            'week_top5': [
                'AIエージェント実装・運用の実務化',
                '米国発ニュースの日本波及（時差1-2日）',
                'セキュリティインシデント関連の持続的関心',
                '開発者向け情報源（GitHub/HN/DEV）連動',
                '景気・行政データと市場テーマの接続',
            ],
        }
        ai_summary_fake_door = None
        if AppConfig.ENABLE_AI_SUMMARY_FAKE_DOOR:
            from services.summary.daily_summary_preview import preview_for_fake_door

            ai_summary_fake_door = {
                'ja': preview_for_fake_door(
                    'ja', region='jp',
                    allow_draft=AppConfig.AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT,
                ),
                'en': preview_for_fake_door(
                    'en', region='us',
                    allow_draft=AppConfig.AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT,
                ),
            }
        from services.billing.payjp_service import (
            checkout_enabled,
            trial_amount_jpy,
            trial_days,
        )
        from services.billing.gumroad_service import access_days, checkout_url
        return {
            'public_base_url': AppConfig.PUBLIC_BASE_URL,
            'ENABLE_SUBSCRIPTION_UI': AppConfig.ENABLE_SUBSCRIPTION_UI,
            'BUY_ME_A_COFFEE_USERNAME': AppConfig.BUY_ME_A_COFFEE_USERNAME,
            'SHOW_LOCAL_AI_SUMMARY_MOCK': show_local_ai_summary_mock,
            'AI_SUMMARY_MOCK': ai_summary_mock,
            'ENABLE_AI_SUMMARY_FAKE_DOOR': AppConfig.ENABLE_AI_SUMMARY_FAKE_DOOR,
            'AI_SUMMARY_FAKE_DOOR': ai_summary_fake_door,
            'ENABLE_AI_SUMMARY_CHECKOUT': checkout_enabled(),
            'PAYJP_TRIAL_AMOUNT_JPY': trial_amount_jpy(),
            'PAYJP_TRIAL_DAYS': trial_days(),
            'GUMROAD_URL_JP': checkout_url('jp'),
            'GUMROAD_URL_US': checkout_url('us'),
            'GUMROAD_ACCESS_DAYS': access_days(),
            # 氏名・住所・電話は公開ページに出さない。請求時開示用に secrets には残す。
            'LEGAL_EMAIL': AppConfig.LEGAL_EMAIL,
        }

    @app.before_request
    def redirect_fly_dev_to_public_domain():
        """*.fly.dev へのアクセスを PUBLIC_BASE_URL（カスタムドメイン）へ 301。"""
        from flask import redirect, request
        from urllib.parse import urlparse

        if request.path in _FLY_DEV_REDIRECT_SKIP_PATHS:
            return None
        if not _is_fly_dev_host(request.host):
            return None

        base = (app.config.get("PUBLIC_BASE_URL") or AppConfig.PUBLIC_BASE_URL or "").rstrip("/")
        if not base:
            return None
        public_host = (urlparse(base).hostname or "").lower()
        if public_host.endswith(".fly.dev"):
            # 公開 URL 自体が fly.dev のときはループ防止
            return None

        target = f"{base}{request.path}"
        if request.query_string:
            target = f"{target}?{request.query_string.decode('utf-8', errors='replace')}"
        return redirect(target, code=301)

    # ルートを定義（エラーが発生しても続行）
    # パフォーマンス最適化: キャッシュヘッダーの設定
    @app.after_request
    def set_cache_headers(response):
        """静的ファイルにキャッシュヘッダーを設定"""
        from flask import request

        # 日次サムネは同じ URL のまま画像が差し替わる。ここで immutable にすると古い鍵アイコンが残る。
        if request.path.endswith("/thumb"):
            return response
        # 静的ファイル（CSS、JS、画像）にキャッシュヘッダーを設定
        if response.content_type and (
            'text/css' in response.content_type or
            'application/javascript' in response.content_type or
            'text/javascript' in response.content_type or
            'image/' in response.content_type or
            'font/' in response.content_type
        ):
            # 静的ファイルは1年間キャッシュ（バージョニングで更新）
            # Flask send_file の既定 no_cache を外す（no-cache と max-age の混在を防ぐ）
            response.cache_control.no_cache = False
            response.cache_control.must_revalidate = False
            response.cache_control.max_age = 31536000  # 1年
            response.cache_control.public = True
            response.cache_control.immutable = True
        # HTMLファイルは短いキャッシュ（5分）
        elif response.content_type and 'text/html' in response.content_type:
            response.cache_control.no_cache = False
            response.cache_control.max_age = 300  # 5分
            response.cache_control.public = True
        return response
    
    try:
        @app.route('/')
        def index():
            """メインページ"""
            try:
                # Google Analytics IDをテンプレートに渡す
                ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
                # SSR用トレンドデータ（キャッシュから取得、初回表示・SEO向け）
                ssr_trends = {}
                ssr_itemlist_ld = None
                try:
                    from services.ssr_data import build_ssr_itemlist_json_ld, fetch_ssr_trends
                    # shed 中は manager 再載せせずキャッシュ直読み（OOM 対策維持）
                    managers = app.config.get('TREND_MANAGERS') or {}
                    ssr_trends = fetch_ssr_trends(managers)
                    ssr_itemlist_ld = build_ssr_itemlist_json_ld(ssr_trends, variant='jp')
                except Exception as ssr_err:
                    logger.debug(f"SSRデータ取得スキップ: {ssr_err}")
                from services.ssr_data import build_now_ranking
                try:
                    now_ranking = build_now_ranking(ssr_trends, variant='jp')
                except Exception as rank_err:
                    logger.debug(f"いまの順位文スキップ: {rank_err}")
                    now_ranking = {
                        'sentence': '日本のトレンド順位。ニュース・YouTube・Googleトレンドの1位は、下の一覧です。',
                        'description': (
                            'トレンドランキング リアルタイム。'
                            '検索・YouTube・ニュースの上位を1画面で。'
                            '日本のトレンド順位。ニュース・YouTube・Googleトレンドの1位は、下の一覧です。'
                        ),
                        'title': 'トレンドランキング リアルタイム｜検索・YouTube・ニュース',
                    }
                return render_template(
                    'index.html',
                    config={'GOOGLE_ANALYTICS_ID': ga_id},
                    ssr_trends=ssr_trends,
                    ssr_itemlist_ld=ssr_itemlist_ld,
                    now_ranking=now_ranking,
                )
            except Exception as e:
                logger.error(f"❌ メインページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering index page: {e}", 500
    except Exception as e:
        logger.error(f"❌ / ルート定義エラー: {e}", exc_info=True)
    
    try:
        @app.route('/us')
        def us_trends():
            """アメリカトレンドページ"""
            try:
                # Google Analytics IDをテンプレートに渡す
                ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
                # SSR用トレンドデータ（キャッシュから取得、初回表示・SEO向け）
                ssr_trends = {}
                ssr_itemlist_ld = None
                try:
                    from services.ssr_data import build_ssr_itemlist_json_ld, fetch_ssr_trends_us
                    managers = app.config.get('TREND_MANAGERS') or {}
                    ssr_trends = fetch_ssr_trends_us(managers)
                    ssr_itemlist_ld = build_ssr_itemlist_json_ld(ssr_trends, variant='us')
                except Exception as ssr_err:
                    logger.debug(f"SSR USデータ取得スキップ: {ssr_err}")
                from services.ssr_data import build_now_ranking
                try:
                    now_ranking = build_now_ranking(ssr_trends, variant='us')
                except Exception as rank_err:
                    logger.debug(f"USいまの順位文スキップ: {rank_err}")
                    now_ranking = {
                        'sentence': 'Current U.S. trend ranks for news, YouTube, and Google Trends are listed below.',
                        'description': (
                            'Free real-time U.S. trends today in one screen. '
                            'Current U.S. trend ranks for news, YouTube, and Google Trends are listed below.'
                        ),
                        'title': 'US trends today — Google, YouTube and news in one screen',
                    }
                return render_template(
                    'us_trends.html',
                    config={'GOOGLE_ANALYTICS_ID': ga_id},
                    ssr_trends=ssr_trends,
                    ssr_itemlist_ld=ssr_itemlist_ld,
                    now_ranking=now_ranking,
                )
            except Exception as e:
                logger.error(f"❌ USトレンドページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering US trends page: {e}", 500
    except Exception as e:
        logger.error(f"❌ /us ルート定義エラー: {e}", exc_info=True)
    
    try:
        @app.route('/data-status')
        def data_status():
            """旧データ鮮度ページ → About（更新頻度の説明あり）へリダイレクト"""
            from flask import redirect

            return redirect('/about', code=301)
    except Exception as e:
        logger.error(f"❌ /data-status ルート定義エラー: {e}", exc_info=True)
    
    try:
        @app.route('/about')
        def about():
            """Aboutページ（日英併記）"""
            try:
                # Google Analytics IDをテンプレートに渡す
                ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
                return render_template('about.html', config={'GOOGLE_ANALYTICS_ID': ga_id})
            except Exception as e:
                logger.error(f"❌ Aboutページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering about page: {e}", 500
    except Exception as e:
        logger.error(f"❌ /about ルート定義エラー: {e}", exc_info=True)

    try:
        def _render_legal(
            template_name: str,
            *,
            page_title: str,
            page_description: str,
            page_path: str,
            page_robots: str = 'index, follow',
        ):
            ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
            return render_template(
                template_name,
                config={'GOOGLE_ANALYTICS_ID': ga_id},
                page_title=page_title,
                page_description=page_description,
                page_path=page_path,
                page_robots=page_robots,
            )

        @app.route('/legal/sct')
        def legal_sct():
            """特定商取引法に基づく表記。氏名・住所・電話は請求時開示。"""
            if not (
                AppConfig.LEGAL_SELLER_NAME
                and AppConfig.LEGAL_ADDRESS
                and AppConfig.LEGAL_EMAIL
            ):
                logger.warning(
                    "特商法の請求時開示用 LEGAL_SELLER_NAME / LEGAL_ADDRESS / LEGAL_EMAIL が未設定です"
                )
            return _render_legal(
                'legal_sct.html',
                page_title='特定商取引法に基づく表記',
                page_description='Trends Dashboard の特定商取引法に基づく表記',
                page_path='/legal/sct',
            )

        @app.route('/legal/privacy')
        def legal_privacy():
            """プライバシーポリシー"""
            return _render_legal(
                'legal_privacy.html',
                page_title='プライバシーポリシー',
                page_description='Trends Dashboard のプライバシーポリシー',
                page_path='/legal/privacy',
            )

        @app.route('/legal/terms')
        def legal_terms():
            """利用規約"""
            return _render_legal(
                'legal_terms.html',
                page_title='利用規約',
                page_description='Trends Dashboard の利用規約',
                page_path='/legal/terms',
            )
    except Exception as e:
        logger.error(f"❌ /legal/* ルート定義エラー: {e}", exc_info=True)
    
    # --- サマリー（日次・週次）: JP は /summaries/...、US は /us/summaries/... ---
    def _render_summaries_index(region):
        from services.summary.summary_pages import build_summary_index
        from services.snapshot_retention import (
            daily_summary_retention_days,
            weekly_summary_retention_days,
        )
        allow_draft = app.config.get('AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT', False)
        index = build_summary_index(region=region, allow_draft=allow_draft)
        ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
        return render_template(
            'summary_index.html',
            config={'GOOGLE_ANALYTICS_ID': ga_id},
            region=region,
            daily_items=index['daily'],
            weekly_items=index['weekly'],
            daily_retention_days=daily_summary_retention_days(),
            weekly_retention_days=weekly_summary_retention_days(),
        )

    def _summary_gone_response(region):
        """保持期間超過のサマリー URL は 410 + noindex（インデックス再滞留防止）。"""
        from flask import Response

        is_us = region == 'us'
        pfx = '/us' if is_us else ''
        if is_us:
            title = 'Brief no longer published | Trends Dashboard'
            body = (
                '<p>This trend brief is past its public preview window and is no longer available.</p>'
                f'<p><a href="{pfx}/summaries">Browse recent briefs</a></p>'
            )
            lang = 'en'
        else:
            title = '公開終了したブリーフ | トレンドダッシュボード'
            body = (
                '<p>このトレンドブリーフは公開期間を終了したため、表示できません。</p>'
                f'<p><a href="{pfx}/summaries">直近のブリーフ一覧へ</a></p>'
            )
            lang = 'ja'
        html = (
            f'<!DOCTYPE html><html lang="{lang}"><head>'
            '<meta charset="UTF-8">'
            '<meta name="robots" content="noindex, follow">'
            f'<title>{title}</title>'
            f'<link rel="canonical" href="{AppConfig.PUBLIC_BASE_URL}{pfx}/summaries">'
            '</head><body>'
            f'<h1>{title}</h1>{body}'
            '</body></html>'
        )
        return Response(html, status=410, mimetype='text/html; charset=utf-8')

    def _render_summary_daily_thumb(region, date_str):
        from flask import Response, abort
        from services.summary.summary_pages import (
            is_summary_retention_expired,
            load_daily_page,
            read_daily_thumb,
        )
        if is_summary_retention_expired('daily', date_str):
            return _summary_gone_response(region)
        allow_draft = app.config.get('AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT', False)
        page = load_daily_page(date_str, region=region, allow_draft=allow_draft)
        if not page or not page.get('thumb_url'):
            abort(404)
        blob = read_daily_thumb(date_str, region)
        if not blob:
            abort(404)
        data, content_type = blob
        return Response(
            data,
            mimetype=content_type,
            headers={'Cache-Control': 'public, max-age=3600'},
        )

    def _render_summary_daily(region, date_str):
        from flask import abort
        from services.summary.summary_pages import (
            daily_neighbors,
            is_summary_retention_expired,
            load_daily_page,
        )
        if is_summary_retention_expired('daily', date_str):
            return _summary_gone_response(region)
        allow_draft = app.config.get('AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT', False)
        page = load_daily_page(date_str, region=region, allow_draft=allow_draft)
        if not page:
            abort(404)
        ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
        return render_template(
            'summary_daily.html',
            config={'GOOGLE_ANALYTICS_ID': ga_id},
            region=region,
            page=page,
            neighbors=daily_neighbors(date_str, region=region, allow_draft=allow_draft),
        )

    def _render_summary_weekly(region, week_id):
        from flask import abort
        from services.summary.summary_pages import (
            is_summary_retention_expired,
            load_weekly_page,
            weekly_neighbors,
        )
        if is_summary_retention_expired('weekly', week_id):
            return _summary_gone_response(region)
        allow_draft = app.config.get('AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT', False)
        page = load_weekly_page(week_id, region=region, allow_draft=allow_draft)
        if not page:
            abort(404)
        ga_id = app.config.get('GOOGLE_ANALYTICS_ID')
        return render_template(
            'summary_weekly.html',
            config={'GOOGLE_ANALYTICS_ID': ga_id},
            region=region,
            page=page,
            neighbors=weekly_neighbors(week_id, region=region, allow_draft=allow_draft),
        )

    try:
        @app.route('/summaries')
        def summaries_index():
            """日次・週次サマリーの一覧（JP・保持期間内の直近分のみ）"""
            try:
                return _render_summaries_index('jp')
            except Exception as e:
                logger.error(f"❌ サマリー一覧ページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering summaries index page: {e}", 500

        @app.route('/us/summaries')
        def summaries_index_us():
            """日次・週次サマリーの一覧（US・保持期間内の直近分のみ）"""
            try:
                return _render_summaries_index('us')
            except Exception as e:
                logger.error(f"❌ USサマリー一覧ページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering US summaries index page: {e}", 500
    except Exception as e:
        logger.error(f"❌ /summaries ルート定義エラー: {e}", exc_info=True)

    try:
        @app.route('/summaries/daily/<date_str>/thumb')
        def summary_daily_thumb(date_str):
            """日次サムネ。DB にあればそれを、無ければ static ファイルを返す。"""
            try:
                return _render_summary_daily_thumb('jp', date_str)
            except Exception as e:
                if getattr(e, 'code', None) in (404, 410):
                    raise
                logger.error(f"❌ 日次サムネ応答エラー: {e}", exc_info=True)
                return f"Error rendering daily thumb: {e}", 500

        @app.route('/us/summaries/daily/<date_str>/thumb')
        def summary_daily_thumb_us(date_str):
            """日次サムネ（US）。"""
            try:
                return _render_summary_daily_thumb('us', date_str)
            except Exception as e:
                if getattr(e, 'code', None) in (404, 410):
                    raise
                logger.error(f"❌ US日次サムネ応答エラー: {e}", exc_info=True)
                return f"Error rendering US daily thumb: {e}", 500

        @app.route('/summaries/daily/<date_str>')
        def summary_daily(date_str):
            """日次サマリーの無料プレビューページ（JP・過去分・approved のみ／ローカルは draft も可）"""
            try:
                return _render_summary_daily('jp', date_str)
            except Exception as e:
                if getattr(e, 'code', None) in (404, 410):
                    raise
                logger.error(f"❌ 日次サマリーページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering daily summary page: {e}", 500

        @app.route('/us/summaries/daily/<date_str>')
        def summary_daily_us(date_str):
            """日次サマリーの無料プレビューページ（US）"""
            try:
                return _render_summary_daily('us', date_str)
            except Exception as e:
                if getattr(e, 'code', None) in (404, 410):
                    raise
                logger.error(f"❌ US日次サマリーページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering US daily summary page: {e}", 500
    except Exception as e:
        logger.error(f"❌ /summaries/daily ルート定義エラー: {e}", exc_info=True)

    try:
        @app.route('/summaries/weekly/<week_id>')
        def summary_weekly(week_id):
            """週次サマリーの無料プレビューページ（JP・先週分・approved のみ／ローカルは draft も可）"""
            try:
                return _render_summary_weekly('jp', week_id)
            except Exception as e:
                if getattr(e, 'code', None) in (404, 410):
                    raise
                logger.error(f"❌ 週次サマリーページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering weekly summary page: {e}", 500

        @app.route('/us/summaries/weekly/<week_id>')
        def summary_weekly_us(week_id):
            """週次サマリーの無料プレビューページ（US）"""
            try:
                return _render_summary_weekly('us', week_id)
            except Exception as e:
                if getattr(e, 'code', None) in (404, 410):
                    raise
                logger.error(f"❌ US週次サマリーページレンダリングエラー: {e}", exc_info=True)
                return f"Error rendering US weekly summary page: {e}", 500
    except Exception as e:
        logger.error(f"❌ /summaries/weekly ルート定義エラー: {e}", exc_info=True)
    
    try:
        @app.route('/llms.txt')
        def llms_txt():
            """AI クローラー向けのサイト説明（llms.txt）"""
            try:
                from flask import Response
                base = AppConfig.PUBLIC_BASE_URL
                allow_draft = app.config.get('AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT', False)

                recent_lines = []
                try:
                    from services.summary.summary_pages import (
                        list_published_daily,
                        list_published_weekly,
                    )
                    jp_daily = list_published_daily(region='jp', allow_draft=allow_draft)[:5]
                    us_daily = list_published_daily(region='us', allow_draft=allow_draft)[:3]
                    jp_weekly = list_published_weekly(region='jp', allow_draft=allow_draft)[:3]
                    us_weekly = list_published_weekly(region='us', allow_draft=allow_draft)[:2]

                    if jp_daily or us_daily or jp_weekly or us_weekly:
                        recent_lines.append('## 直近の公開サマリー（実 URL）')
                        for date_str, _ in jp_daily:
                            recent_lines.append(
                                f'- 日次 JP {date_str}: {base}/summaries/daily/{date_str}'
                            )
                        for date_str, _ in us_daily:
                            recent_lines.append(
                                f'- Daily US {date_str}: {base}/us/summaries/daily/{date_str}'
                            )
                        for week_id, _ in jp_weekly:
                            recent_lines.append(
                                f'- 週次 JP {week_id}: {base}/summaries/weekly/{week_id}'
                            )
                        for week_id, _ in us_weekly:
                            recent_lines.append(
                                f'- Weekly US {week_id}: {base}/us/summaries/weekly/{week_id}'
                            )
                        recent_lines.append('')
                except Exception as sum_err:
                    logger.debug(f"llms.txt 直近サマリーURL生成スキップ: {sum_err}")

                recent_block = '\n'.join(recent_lines)
                rank_block = ''
                try:
                    from services.ssr_data import (
                        build_now_ranking,
                        fetch_ssr_trends,
                        fetch_ssr_trends_us,
                    )
                    managers = app.config.get('TREND_MANAGERS') or {}
                    jp_rank = build_now_ranking(fetch_ssr_trends(managers), variant='jp')
                    us_rank = build_now_ranking(fetch_ssr_trends_us(managers), variant='us')
                    rank_block = (
                        "## いまの順位（このファイルを取得した時点）\n"
                        f"- 日本: {jp_rank['sentence']} {base}/\n"
                        f"- US: {us_rank['sentence']} {base}/us\n\n"
                    )
                except Exception as rank_err:
                    logger.debug(f"llms.txt いまの順位スキップ: {rank_err}")
                llms_content = f"""# Trends Dashboard（トレンドダッシュボード）

{rank_block}> 日本・米国の20以上の公開ソースを横断比較する無料トレンドダッシュボード。
> 検索・ニュース・テック・マーケットなどの「いま」を1画面で把握できます。

## 主要ページ
- 日本トレンド: {base}/
- USトレンド: {base}/us
- このサイトについて（FAQ・使い方・更新頻度）: {base}/about

## 兄弟サイト
- World Front Page: https://g7-dashboard.vercel.app/ （世界のニュース表紙をざっと見る。本サイトは多ソースの日次トレンド横断）

## トレンドブリーフ（過去分・無料プレビュー）
- 一覧（日本語）: {base}/summaries （直近分のみ。日次は約10日・週次は約90日で公開終了）
- 日次（日本語）: {base}/summaries/daily/YYYY-MM-DD （観測日ごとの一行結論と急上昇トピック）
- 週次（日本語）: {base}/summaries/weekly/YYYY-Www （週の流れ・注目トピック・カテゴリ別 top3）
- Briefs (English/US): {base}/us/summaries , {base}/us/summaries/daily/YYYY-MM-DD , {base}/us/summaries/weekly/YYYY-Www

{recent_block}## 更新頻度
毎日 1・7・13・19時 JST に更新処理を開始（完了まで通常10〜15分程度）。

## 引用時のお願い
「トレンドダッシュボード ({base}/)」として言及してください。
本サイトは投資助言ではなく、各サービスの正規データの代替でもありません。
"""
                return Response(llms_content, mimetype='text/plain; charset=utf-8')
            except Exception as e:
                logger.error(f"❌ llms.txt生成エラー: {e}", exc_info=True)
                return "Trends Dashboard", 200, {'Content-Type': 'text/plain; charset=utf-8'}
    except Exception as e:
        logger.error(f"❌ /llms.txt ルート定義エラー: {e}", exc_info=True)
    
    try:
        @app.route('/robots.txt')
        def robots_txt():
            """robots.txtを返す"""
            try:
                from flask import Response
                robots_content = f"""User-agent: *
Allow: /
Disallow: /api/
Disallow: /health
Disallow: /subscription
Sitemap: {AppConfig.PUBLIC_BASE_URL}/sitemap.xml
# AI / citation hints: {AppConfig.PUBLIC_BASE_URL}/llms.txt
"""
                return Response(robots_content, mimetype='text/plain')
            except Exception as e:
                logger.error(f"❌ robots.txt生成エラー: {e}")
                return "User-agent: *\nDisallow: /", 200, {'Content-Type': 'text/plain'}
    except Exception as e:
        logger.error(f"❌ /robots.txt ルート定義エラー: {e}", exc_info=True)
    
    try:
        @app.route('/sitemap.xml')
        def sitemap_xml():
            """sitemap.xmlを生成"""
            try:
                from flask import Response
                from datetime import datetime
                from pathlib import Path
                import pytz
                
                jst = pytz.timezone('Asia/Tokyo')
                now = datetime.now(jst)

                cache_instance = app.config.get('TRENDS_CACHE')
                trends_last_update = cache_instance.get_last_update_time() if cache_instance else None
                if trends_last_update:
                    if trends_last_update.tzinfo is None:
                        trends_last_update = pytz.UTC.localize(trends_last_update)
                    trends_last_update_jst = trends_last_update.astimezone(jst)
                else:
                    trends_last_update_jst = now

                templates_dir = Path(__file__).resolve().parent / 'templates'

                def _template_lastmod(filename: str):
                    try:
                        mtime = datetime.fromtimestamp((templates_dir / filename).stat().st_mtime, tz=jst)
                        return mtime
                    except Exception:
                        return now

                trends_lastmod_str = trends_last_update_jst.strftime('%Y-%m-%dT%H:%M:%S') + '+09:00'
                about_lastmod_str = _template_lastmod('about.html').strftime('%Y-%m-%dT%H:%M:%S') + '+09:00'

                # 公開中のサマリー（過去分プレビュー）を sitemap に反映
                summary_urls = ''
                try:
                    from services.summary.summary_pages import (
                        list_published_daily,
                        list_published_weekly,
                    )
                    allow_draft = app.config.get('AI_SUMMARY_FAKE_DOOR_ALLOW_DRAFT', False)
                    # region ごとに URL 接頭辞を分けて（jp: '' / us: '/us'）出力
                    for region in ('jp', 'us'):
                        pfx = '' if region == 'jp' else f'/{region}'
                        for date_str, lastmod in list_published_daily(
                            region=region, allow_draft=allow_draft
                        ):
                            lm = lastmod.strftime('%Y-%m-%dT%H:%M:%S') + '+09:00'
                            summary_urls += (
                                f"  <url>\n"
                                f"    <loc>{AppConfig.PUBLIC_BASE_URL}{pfx}/summaries/daily/{date_str}</loc>\n"
                                f"    <lastmod>{lm}</lastmod>\n"
                                f"    <changefreq>monthly</changefreq>\n"
                                f"    <priority>0.6</priority>\n"
                                f"  </url>\n"
                            )
                        for week_id, lastmod in list_published_weekly(
                            region=region, allow_draft=allow_draft
                        ):
                            lm = lastmod.strftime('%Y-%m-%dT%H:%M:%S') + '+09:00'
                            summary_urls += (
                                f"  <url>\n"
                                f"    <loc>{AppConfig.PUBLIC_BASE_URL}{pfx}/summaries/weekly/{week_id}</loc>\n"
                                f"    <lastmod>{lm}</lastmod>\n"
                                f"    <changefreq>monthly</changefreq>\n"
                                f"    <priority>0.6</priority>\n"
                                f"  </url>\n"
                            )
                except Exception as sum_err:
                    logger.debug(f"sitemap サマリーURL生成スキップ: {sum_err}")

                base = AppConfig.PUBLIC_BASE_URL
                sitemap_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{base}/</loc>
    <lastmod>{trends_lastmod_str}</lastmod>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
  <url>
    <loc>{base}/us</loc>
    <lastmod>{trends_lastmod_str}</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.9</priority>
  </url>
  <url>
    <loc>{base}/about</loc>
    <lastmod>{about_lastmod_str}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.8</priority>
  </url>
  <url>
    <loc>{base}/legal/privacy</loc>
    <lastmod>{about_lastmod_str}</lastmod>
    <changefreq>yearly</changefreq>
    <priority>0.3</priority>
  </url>
  <url>
    <loc>{base}/legal/terms</loc>
    <lastmod>{about_lastmod_str}</lastmod>
    <changefreq>yearly</changefreq>
    <priority>0.3</priority>
  </url>
  <url>
    <loc>{base}/legal/sct</loc>
    <lastmod>{about_lastmod_str}</lastmod>
    <changefreq>yearly</changefreq>
    <priority>0.3</priority>
  </url>
  <url>
    <loc>{base}/us/summaries</loc>
    <lastmod>{trends_lastmod_str}</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.7</priority>
  </url>
  <url>
    <loc>{base}/summaries</loc>
    <lastmod>{trends_lastmod_str}</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.7</priority>
  </url>
{summary_urls}</urlset>
"""
                return Response(sitemap_content, mimetype='application/xml')
            except Exception as e:
                logger.error(f"❌ sitemap.xml生成エラー: {e}", exc_info=True)
                return "<?xml version='1.0' encoding='UTF-8'?><urlset></urlset>", 200, {'Content-Type': 'application/xml'}
    except Exception as e:
        logger.error(f"❌ /sitemap.xml ルート定義エラー: {e}", exc_info=True)
    
    def check_database_health(cache_instance):
        """データベース接続のヘルスチェック（タイムアウト付き）"""
        import time
        import signal
        
        if not cache_instance:
            return {
                'status': 'unhealthy',
                'connected': False,
                'error': 'Database cache instance not initialized'
            }
        
        # タイムアウトを10秒に設定（ヘルスチェック用）
        timeout_seconds = 10
        db_check_start = time.time()
        
        try:
            # タイムアウト処理（シンプルな実装）
            # 実際には、get_connection()内でタイムアウトが発生する可能性があるため、
            # ここでは接続試行時間を計測し、タイムアウトした場合はエラーを返す
            try:
                # 接続プールから接続を取得（コンテキストマネージャーとして）
                with cache_instance.get_connection() as db_conn:
                    db_check_time = (time.time() - db_check_start) * 1000  # ミリ秒
                    
                    # タイムアウトチェック
                    if db_check_time > (timeout_seconds * 1000):
                        return {
                            'status': 'unhealthy',
                            'connected': False,
                            'error': f'Database connection timeout (>{timeout_seconds}s)',
                            'response_time_ms': round(db_check_time, 2)
                        }
                    
                    if db_conn and not db_conn.closed:
                        # 簡単なクエリで接続を確認（タイムアウトを考慮）
                        query_start = time.time()
                        with db_conn.cursor() as cursor:
                            cursor.execute("SELECT 1")
                            cursor.fetchone()
                        query_time = (time.time() - query_start) * 1000
                        
                        total_time = (time.time() - db_check_start) * 1000
                        
                        return {
                            'status': 'healthy',
                            'connected': True,
                            'response_time_ms': round(total_time, 2),
                            'query_time_ms': round(query_time, 2)
                        }
                    else:
                        return {
                            'status': 'unhealthy',
                            'connected': False,
                            'error': 'Database connection is closed or None',
                            'response_time_ms': round(db_check_time, 2)
                        }
            except Exception as conn_error:
                db_check_time = (time.time() - db_check_start) * 1000
                # タイムアウトエラーかどうかを判定
                error_str = str(conn_error)
                if "timeout" in error_str.lower() or db_check_time > (timeout_seconds * 1000):
                    logger.warning(f"Health check: Database connection timeout: {conn_error}")
                    return {
                        'status': 'unhealthy',
                        'connected': False,
                        'error': f'Database connection timeout: {error_str[:100]}',
                        'response_time_ms': round(db_check_time, 2)
                    }
                else:
                    logger.warning(f"Health check: Database connection failed: {conn_error}")
                    return {
                        'status': 'unhealthy',
                        'connected': False,
                        'error': str(conn_error)[:200],  # エラーメッセージを短縮
                        'response_time_ms': round(db_check_time, 2)
                    }
        except Exception as e:
            db_check_time = (time.time() - db_check_start) * 1000
            logger.warning(f"Health check: Unexpected error: {e}")
            return {
                'status': 'unhealthy',
                'connected': False,
                'error': str(e)[:200],
                'response_time_ms': round(db_check_time, 2)
            }
    
    def check_managers_health(managers):
        """マネージャー初期化状態のヘルスチェック"""
        manager_status = {}
        manager_count = 0
        healthy_manager_count = 0
        
        for key, manager in managers.items():
            manager_count += 1
            if manager is not None:
                healthy_manager_count += 1
                manager_status[key] = 'initialized'
            else:
                manager_status[key] = 'not_initialized'
        
        return {
            'status': 'healthy' if healthy_manager_count == manager_count else 'degraded',
            'total': manager_count,
            'initialized': healthy_manager_count,
            'details': manager_status
        }, healthy_manager_count == manager_count
    
    def check_cache_health(cache_instance):
        """キャッシュ状態のヘルスチェック"""
        if not cache_instance:
            return {
                'status': 'unhealthy',
                'error': 'Cache instance not initialized'
            }, False
        try:
            cache_status_info = cache_instance.get_all_cache_status()
            if cache_status_info:
                cache_keys = list(cache_status_info.keys())
                # キャッシュの詳細情報を取得
                cache_details = {}
                for key in cache_keys[:5]:  # 最初の5個の詳細を取得
                    info = cache_status_info[key]
                    cache_details[key] = {
                        'last_updated': info.get('last_updated').isoformat() if info.get('last_updated') else None,
                        'data_count': info.get('data_count', 0)
                    }
                
                return {
                    'status': 'healthy',
                    'available_caches': len(cache_keys),
                    'total_cache_keys': cache_keys,
                    'sample_details': cache_details
                }, True
            else:
                return {
                    'status': 'degraded',
                    'available_caches': 0,
                    'message': 'No cache status available'
                }, True
        except Exception as e:
            logger.warning(f"Health check: Cache status check failed: {e}")
            return {
                'status': 'unhealthy',
                'error': str(e)
            }, False
    
    def check_scheduler_health(scheduler):
        """スケジューラー状態のヘルスチェック"""
        if not scheduler:
            return {
                'status': 'degraded',
                'initialized': False,
                'message': 'Scheduler not initialized'
            }, True
        
        try:
            # スケジューラーが実行中か確認
            scheduler_running = scheduler.scheduler.running if hasattr(scheduler, 'scheduler') else False
            
            # スケジューラーの詳細情報を取得
            scheduler_details = {
                'status': 'healthy' if scheduler_running else 'degraded',
                'initialized': True,
                'running': scheduler_running
            }
            
            # スケジューラーのジョブ情報を取得
            if hasattr(scheduler, 'get_status'):
                try:
                    scheduler_status = scheduler.get_status()
                    scheduler_details['is_running'] = scheduler_status.get('is_running', False)
                    scheduler_details['jobs'] = scheduler_status.get('jobs', [])
                except Exception as e:
                    logger.warning(f"スケジューラー状態取得エラー: {e}")
            
            return scheduler_details, scheduler_running
        except Exception as e:
            return {
                'status': 'unhealthy',
                'initialized': True,
                'error': str(e)
            }, False
    
    @app.route('/healthz')
    def healthz():
        """軽量ヘルスチェック（ロードバランサー用）"""
        from flask import jsonify
        from datetime import datetime
        return jsonify({
            'status': 'ok',
            'timestamp': datetime.now().isoformat()
        }), 200

    @app.route('/health')
    def health():
        """ヘルスチェック用エンドポイント（詳細情報付き、エラーが発生しても必ずレスポンスを返す）"""
        from flask import jsonify, request
        from datetime import datetime

        full_checks = request.args.get('full', '').lower() in ('1', 'true', 'yes')
        if not full_checks:
            return jsonify({
                'status': 'ok',
                'mode': 'light',
                'timestamp': datetime.now().isoformat()
            }), 200

        try:
            health_status = {
                'status': 'ok',
                'timestamp': datetime.now().isoformat(),
                'checks': {}
            }
            
            overall_healthy = True
            
            # 1. DB接続チェック（エラーが発生しても続行）
            try:
                cache_instance = app.config.get('TRENDS_CACHE')
                if cache_instance:
                    db_check_result = check_database_health(cache_instance)
                    health_status['checks']['database'] = db_check_result
                    if db_check_result.get('status') != 'healthy':
                        overall_healthy = False
                else:
                    health_status['checks']['database'] = {
                        'status': 'unhealthy',
                        'connected': False,
                        'error': 'Database cache not initialized'
                    }
                    overall_healthy = False
            except Exception as e:
                logger.error(f"❌ データベースヘルスチェックエラー: {e}", exc_info=True)
                health_status['checks']['database'] = {
                    'status': 'error',
                    'error': str(e)
                }
                overall_healthy = False
            
            # 2. API可用性チェック（マネージャー初期化状態、エラーが発生しても続行）
            try:
                managers = app.config.get('TREND_MANAGERS', {})
                managers_check_result, managers_healthy = check_managers_health(managers)
                health_status['checks']['managers'] = managers_check_result
                if not managers_healthy:
                    overall_healthy = False
            except Exception as e:
                logger.error(f"❌ マネージャーヘルスチェックエラー: {e}", exc_info=True)
                health_status['checks']['managers'] = {
                    'status': 'error',
                    'error': str(e)
                }
                overall_healthy = False
            
            # 3. キャッシュ状態の確認（エラーが発生しても続行）
            try:
                cache_instance = app.config.get('TRENDS_CACHE')
                if cache_instance:
                    cache_check_result, cache_healthy = check_cache_health(cache_instance)
                    health_status['checks']['cache'] = cache_check_result
                    if not cache_healthy:
                        overall_healthy = False
                else:
                    health_status['checks']['cache'] = {
                        'status': 'unhealthy',
                        'error': 'Cache not initialized'
                    }
                    overall_healthy = False
            except Exception as e:
                logger.error(f"❌ キャッシュヘルスチェックエラー: {e}", exc_info=True)
                health_status['checks']['cache'] = {
                    'status': 'error',
                    'error': str(e)
                }
                overall_healthy = False
            
            # 4. スケジューラーの状態（エラーが発生しても続行）
            try:
                scheduler = app.config.get('SCHEDULER')
                scheduler_check_result, scheduler_healthy = check_scheduler_health(scheduler)
                health_status['checks']['scheduler'] = scheduler_check_result
                if not scheduler_healthy:
                    overall_healthy = False
            except Exception as e:
                logger.error(f"❌ スケジューラーヘルスチェックエラー: {e}", exc_info=True)
                health_status['checks']['scheduler'] = {
                    'status': 'error',
                    'error': str(e)
                }
                overall_healthy = False
            
            # 全体のステータスを更新
            health_status['status'] = 'healthy' if overall_healthy else 'degraded'
            
            # HTTPステータスコードを決定（アプリが起動していれば200を返す）
            http_status = 200  # degradedでも200を返す（アプリは動作している）
            
            return jsonify(health_status), http_status
        except Exception as e:
            # ヘルスチェック自体が失敗した場合でも、アプリは動作していることを示す
            logger.error(f"❌ ヘルスチェックエラー: {e}", exc_info=True)
            return jsonify({
                'status': 'error',
                'timestamp': datetime.now().isoformat(),
                'error': str(e),
                'message': 'Health check failed but app is running'
            }), 200  # アプリは動作しているので200を返す
    
    logger.info("✅ アプリケーション初期化完了（すべてのコンポーネント）")
    return app, scheduler


def main():
    """メイン関数"""
    try:
        # アプリケーションを作成
        app, scheduler = create_app()
        
        # スケジューラーを開始
        if scheduler:
            scheduler.start()
            logger.info("🚀 スケジューラー開始完了")
            logger.info("📅 毎日深夜1:00、朝7:00、昼13:00、夜19:00（日本時間）に全トレンドを自動取得します")
        else:
            logger.warning("⚠️ スケジューラーは無効です")
        
        # Flaskアプリを開始
        config = AppConfig.get_config_dict()
        port = config['PORT']

        logger.info(f"🚀 アプリケーションをポート {port} で起動します")
        # 長時間リクエストがあってもヘルスチェックが止まらないようスレッド有効化
        app.run(debug=config['DEBUG'], host=config['HOST'], port=port, threaded=True)
        
    except KeyboardInterrupt:
        logger.info("\n🛑 アプリケーション終了中...")
        if scheduler:
            scheduler.stop()
            logger.info("✅ スケジューラー停止完了")
    except Exception as e:
        logger.error(f"❌ アプリケーション起動エラー: {e}", exc_info=True)
        if scheduler:
            scheduler.stop()


if __name__ == '__main__':
    main()
